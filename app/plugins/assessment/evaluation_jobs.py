import json
import sqlite3
from datetime import UTC, datetime

from app.adapters.agnes import AgnesClient
from app.core.llm_config import client_for_config, freeze_request
from app.core.model_diagnostics import log_event, started_at
from app.core.model_jobs import (
    ModelJobError,
    _claim_job,
    assert_job_owner,
    create_job,
    fail_job,
    job_lease_heartbeat,
    update_model_request_owned,
)
from app.core.model_json import complete_json, parse_model_json
from app.learning.evaluations import (
    EvaluationValidationError,
    adopt_model_evaluation,
)
from app.learning.reference_state import assessment_reference, reference_explicitly_indeterminate
from app.learning.theory_design_evidence import guided_evidence
from app.storage.ids import new_id
from app.storage.transactions import transaction


def create_reevaluation_job(connection, attempt_id, request_key):
    from app.core.plugin_runtime import assert_purpose_available
    assert_purpose_available(connection, 'theory_evaluation')
    if not request_key or len(request_key) > 200:
        raise ModelJobError("请求标识不能为空或超过 200 字符")
    with transaction(connection):
        existing = connection.execute("SELECT j.id,t.attempt_id FROM model_job j JOIN evaluation_job_target t "
                                      "ON t.job_id=j.id WHERE j.business_key=?", (f"reevaluation:{request_key}",)).fetchone()
        if existing:
            if existing["attempt_id"] != attempt_id:
                raise ModelJobError("同一请求标识不能用于不同作答")
            return existing["id"]
        answer = connection.execute("SELECT a.id FROM attempt a JOIN task t ON t.id=a.task_id "
                                    "JOIN question q ON q.id=t.question_id WHERE a.id=? "
                                    "AND a.submitted_at IS NOT NULL AND a.answer_text IS NOT NULL "
                                    "AND q.question_type='theory'", (attempt_id,)).fetchone()
        if answer is None:
            raise ModelJobError("没有已保存的理论作答可重新评价")
        job_id = new_id("job")
        now = datetime.now(UTC).isoformat()
        create_job(connection, job_id, f"reevaluation:{request_key}", "theory_evaluation", now)
        connection.execute("INSERT INTO evaluation_job_target VALUES (?,?)", (job_id, attempt_id))
        context = _load_job_context(connection, job_id)
        freeze_request(connection, job_id, "theory_evaluation", _evaluation_input(connection, context))
        return job_id


def run_evaluation_job(connection, job_id: str, client: AgnesClient | None = None) -> str:
    from app.core.plugin_runtime import model_task
    return model_task(connection, "theory_evaluation").run_job(connection, job_id, client)


def _run_job(connection, job_id, client=None):
    from app.core.plugin_runtime import require_plugin, runtime_token
    require_plugin(connection, 'assessment')
    owner_token = runtime_token(connection)
    job = connection.execute('SELECT purpose,owner_plugin_id FROM model_job WHERE id=?', (job_id,)).fetchone()
    if job is None or job['purpose'] != 'theory_evaluation' or job['owner_plugin_id'] != 'assessment':
        raise ModelJobError('没有可执行的理论评价任务；原请求保留')
    context = _claim_job(connection, job_id, expected_token=owner_token)
    if context.get("result_id"):
        return context["result_id"]
    execution_id = context["execution_id"]
    log_event(job_id, "theory_evaluation", execution_id, "claim")
    try:
        with job_lease_heartbeat(connection, job_id, execution_id):
            request = context["request"]
            config = json.loads(request["config_json"])
            model = client or client_for_config(config)
            call_started = started_at()
            reply = complete_json(model, [
                {"role": "system", "content": config["system_prompt"]},
                {"role": "user", "content": request["input_json"]},
            ], config["max_tokens"])
            log_event(job_id, "theory_evaluation", execution_id, "call",
                      started=call_started, reply=reply)
            with transaction(connection):
                update_model_request_owned(connection, job_id, execution_id,
                                           response_text=reply.content, response_model=reply.model)
            payload = parse_model_json(reply.content)
            frozen_input = json.loads(request['input_json'])
            has_text = bool((context['reference_text'] or '').strip())
            indeterminate = (not frozen_input.get('reference_correction')
                             and reference_explicitly_indeterminate(context['reference_text']))
            if isinstance(payload, dict) and payload.get('verdict') != 'unable_to_assess':
                if not has_text:
                    raise EvaluationValidationError("缺少可核验参考文字，不能采用通过或需复习判断；请人工评价")
                if indeterminate:
                    raise EvaluationValidationError('参考明确表示信息不足，不能采用自动评分；请核对参考或手动评价')
            with transaction(connection):
                assert_job_owner(connection, job_id, execution_id)
                evaluation_id = adopt_model_evaluation(
                    connection, context["attempt_id"], payload, set(context["reference_ids"]),
                    datetime.now(UTC), expected_adoption=context["adopted_id"],
                    protect_adoption=True, model_id=reply.model, frozen_input=frozen_input,
                    reference_available=has_text and not indeterminate,
                )
                connection.execute("UPDATE evaluation SET prompt_version=? WHERE id=?", (request["prompt_hash"], evaluation_id))
                update_model_request_owned(connection, job_id, execution_id, response_text=reply.content)
                changed = connection.execute(
                    "UPDATE model_job SET status='complete',result_id=?,error=NULL,updated_at=? WHERE id=? "
                    "AND status='running' AND EXISTS(SELECT 1 FROM model_job_execution x "
                    "WHERE x.job_id=model_job.id AND x.execution_id=? AND x.deadline_at>?)",
                    (evaluation_id, datetime.now(UTC).isoformat(), job_id, execution_id,
                     datetime.now(UTC).isoformat()),
                ).rowcount
                if not changed:
                    raise ModelJobError("job lease changed; late result was not adopted")
            log_event(job_id, "theory_evaluation", execution_id, "adopt")
            return evaluation_id
    except Exception as error:
        log_event(job_id, "theory_evaluation", execution_id, "fail", error=error)
        raise fail_job(connection, job_id, execution_id, error) from error


def _load_job_context(connection: sqlite3.Connection, job_id: str) -> dict:
    row = connection.execute(
        "SELECT a.id AS attempt_id,a.answer_text,v.prompt,v.reference_text,v.id AS version_id,"
        "v.material_status "
        "FROM model_job j JOIN evaluation_job_target target ON target.job_id=j.id "
        "JOIN attempt a ON a.id=target.attempt_id JOIN question_version v ON v.id=a.question_version_id "
        "WHERE j.id=?",
        (job_id,),
    ).fetchone()
    if row is None:
        raise ModelJobError("saved answer for this job was not found")
    reference = assessment_reference(connection, row['version_id'], row['reference_text'], row['material_status'])
    return {"attempt_id": row["attempt_id"], "prompt": row["prompt"], "answer_text": row["answer_text"], **reference}


def _evaluation_input(connection, context):
    data = {"question": context["prompt"], "reference": context["reference_text"],
            "reference_verification": context['reference_verification'], "reference_correction": context['reference_correction'],
            "reference_ids": context["reference_ids"], "user_answer": context["answer_text"]}
    attempt_id = context['attempt_id']
    evidence = guided_evidence(connection, [attempt_id])
    if attempt_id not in evidence:
        return data
    snapshot = evidence[attempt_id]
    if snapshot is None:
        raise ModelJobError('分题作答的冻结快照无法核验，原记录已保留')
    parts = snapshot['parts']
    data['theory_design_format'] = snapshot['format_version']
    data['theory_design'] = {**snapshot, 'parts': [
        {'part_key': part['part_key'], 'question': part['question']} for part in parts]}
    data['user_answer'] = [{key: part[key] for key in ('part_key', 'state', 'answer_text')} for part in parts]
    return data


def load_job(connection, job_id):
    context = _load_job_context(connection, job_id)
    saved = connection.execute('SELECT * FROM model_request WHERE job_id=?', (job_id,)).fetchone()
    context['request'] = dict(saved) if saved else freeze_request(
        connection, job_id, 'theory_evaluation', _evaluation_input(connection, context))
    frozen = json.loads(context['request']['input_json'])
    context['reference_text'] = frozen['reference'] if context['reference_verification']['verified'] else None
    context['reference_ids'] = frozen['reference_ids']
    adopted = connection.execute('SELECT id,corrected_by_user FROM evaluation WHERE attempt_id=? AND adopted=1',
                                 (context['attempt_id'],)).fetchone()
    context['adopted_id'] = ('manual:' + adopted['id'] if adopted['corrected_by_user'] else adopted['id']) if adopted else None
    return context
