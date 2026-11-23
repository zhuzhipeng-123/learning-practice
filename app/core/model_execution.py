"""Explicit model calls for interview and reflection, each with its own job lease."""

import json
from datetime import UTC, datetime

from app.core.llm_config import client_for_config, freeze_request
from app.core.model_diagnostics import log_event, started_at
from app.core.model_jobs import (
    ModelJobError,
    _claim_job,
    assert_job_owner,
    create_job,
    fail_job,
    job_lease_heartbeat,
    load_model_request_owned,
    update_model_request_owned,
)
from app.core.model_json import complete_json
from app.core.plugin_runtime import (
    assert_purpose_available,
    model_task,
    require_plugin,
    runtime_token,
)
from app.storage.ids import new_id
from app.storage.transactions import transaction


def repair_module_reply(
    connection, module, reply, config, model, job_id, execution_id, messages, instruction,
):
    with transaction(connection):
        stored = json.loads(load_model_request_owned(connection, job_id, execution_id)['config_json'])
        stored['format_repair'] = {
            'rejected_response': reply.content,
            'instruction': instruction,
            'max_tokens': config['max_tokens'],
        }
        update_model_request_owned(connection, job_id, execution_id,
                                   config_json=json.dumps(stored, ensure_ascii=False))
    repair_started = started_at()
    fixed = complete_json(model, [*messages, {'role': 'assistant', 'content': reply.content},
                                 {'role': 'user', 'content': instruction}], config['max_tokens'])
    log_event(job_id, module, execution_id, 'repair', started=repair_started, reply=fixed)
    return fixed


def run_module_job(connection, module, target, request_key, client=None, context_override=None, client_factory=None, expected_revision=None, config_override=None, expected_runtime=None):
    handler = model_task(connection, module)
    plugin_id = assert_purpose_available(connection, module)
    owner_token = expected_runtime if expected_runtime is not None else runtime_token(connection)
    if hasattr(handler, 'request_key'):
        request_key = handler.request_key(target, request_key, expected_revision)
    with transaction(connection):
        require_plugin(connection, plugin_id, expected_token=owner_token)
        business_key = f"{module}:{request_key}"
        job = connection.execute("SELECT * FROM model_job WHERE business_key=?", (business_key,)).fetchone()
        if job:
            job_id = job["id"]
            saved = json.loads(connection.execute("SELECT input_json FROM model_request WHERE job_id=?", (job_id,)).fetchone()[0])
            if saved.get("activity_date", saved.get("session_id", saved.get("source_id"))) != target:
                raise ModelJobError("同一请求标识不能用于不同对象")
            if expected_revision is not None and saved.get('conversation_revision', (saved.get('turns') or [{}])[-1].get('id', '')) != expected_revision:
                raise ModelJobError('同一请求标识不能用于不同轮对话')
        else:
            assert_purpose_available(connection, module)
            if hasattr(handler, 'ensure_available'):
                handler.ensure_available(connection)
            if context_override is not None:
                context = context_override
            elif hasattr(handler, 'prepare'):
                context = handler.prepare(connection, target)
            else:
                raise ModelJobError('模型请求缺少已确认的输入上下文')
            if expected_revision is not None and context.get('conversation_revision') != expected_revision:
                raise ModelJobError('对话已更新，请刷新对话，再继续面试')
            job_id = new_id("job")
            now = datetime.now(UTC).isoformat()
            create_job(connection, job_id, business_key, module, now)
            freeze_request(connection, job_id, module, context, config_override=config_override)
    claimed = _claim_job(connection, job_id, context_loader=_load_request, expected_token=owner_token)
    if claimed.get("result_id"):
        require_plugin(connection, plugin_id, expected_token=owner_token)
        return _result(connection, job_id)
    try:
        execution_id = claimed["execution_id"]
        log_event(job_id, module, execution_id, "claim")
        with job_lease_heartbeat(connection, job_id, execution_id):
            request = claimed["request"]
            config = json.loads(request["config_json"])
            model = client or (client_factory or client_for_config)(config)
            messages = [{"role": "system", "content": config["system_prompt"]},
                        {"role": "user", "content": config.get("provider_input_json", request["input_json"])}]
            if hasattr(handler, 'check_execution'):
                handler.check_execution(connection, json.loads(request['input_json']), config,
                                        job_id, execution_id, external=True)
            call_started = started_at()
            if hasattr(handler, 'complete_with_cooldown'):
                reply = handler.complete_with_cooldown(connection, json.loads(request['input_json']),
                                                       config, model, messages, job_id, execution_id)
            elif hasattr(handler, 'raw_completion') and handler.raw_completion(config):
                reply = model.complete(messages, max_tokens=config['max_tokens'])
            else:
                reply = complete_json(model, messages, config['max_tokens'])
            log_event(job_id, module, execution_id, "call", started=call_started, reply=reply)
            with transaction(connection):
                update_model_request_owned(connection, job_id, execution_id,
                                           response_text=reply.content, response_model=reply.model)
            context = json.loads(request['input_json'])
            if hasattr(handler, 'check_reply'):
                reply = handler.check_reply(connection, context, reply, config, model, job_id,
                                            execution_id, messages)
            with transaction(connection):
                assert_job_owner(connection, job_id, execution_id)
                context = json.loads(request["input_json"])
                if hasattr(handler, 'check_execution'):
                    handler.check_execution(connection, context, config, job_id, execution_id, external=False)
                result_id = handler(connection, context, reply.content)
                update_model_request_owned(connection, job_id, execution_id,
                                           response_text=reply.content, response_model=reply.model)
                changed = connection.execute(
                    "UPDATE model_job SET status='complete',result_id=?,updated_at=?,error=NULL WHERE id=? "
                    "AND status='running' AND EXISTS(SELECT 1 FROM model_job_execution x "
                    "WHERE x.job_id=model_job.id AND x.execution_id=? AND x.deadline_at>?)",
                    (result_id, datetime.now(UTC).isoformat(), job_id, execution_id,
                     datetime.now(UTC).isoformat()),
                ).rowcount
                if not changed:
                    raise ModelJobError("请求已过期，迟到结果没有写入学习记录")
            log_event(job_id, module, execution_id, "adopt")
            require_plugin(connection, plugin_id, expected_token=owner_token)
            return _result(connection, job_id)
    except Exception as error:
        log_event(job_id, module, claimed["execution_id"], "fail", error=error)
        safe_error = handler.safe_error(error) if hasattr(handler, 'safe_error') else error
        raise fail_job(connection, job_id, claimed["execution_id"], safe_error) from error


def _load_request(connection, job_id):
    return {"request": dict(connection.execute("SELECT * FROM model_request WHERE job_id=?", (job_id,)).fetchone())}


def _result(connection, job_id):
    row = connection.execute("SELECT j.id AS job_id,j.result_id,r.response_text,r.response_model,r.module,r.input_json "
                             "FROM model_job j JOIN model_request r ON r.job_id=j.id WHERE j.id=?", (job_id,)).fetchone()
    result = {name: row[name] for name in ('job_id','result_id','response_text','response_model')}
    handler = model_task(connection, row['module'])
    return handler.result_view(connection, dict(row), result) if hasattr(handler, 'result_view') else result
