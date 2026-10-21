"""Generate explicit variants while preserving source and model provenance."""

import json
import random
from datetime import UTC, datetime

from app.core.idempotency import _load_idempotent, _save_idempotent
from app.core.model_budget import VARIANT_LIMIT, require_input_budget
from app.core.model_jobs import ModelJobError
from app.core.model_json import parse_model_json
from app.core.plugin_runtime import execute_model as run_module_job
from app.core.plugin_runtime import require_plugin, runtime_token
from app.learning.task_allocation import add_tasks
from app.plugins.free_practice.free_practice import find_new_originals
from app.storage.ids import new_id
from app.storage.transactions import atomic


def validate_variants(context, value):
    items = value.get('questions') if isinstance(value, dict) else None
    originals = {q['id']: q for q in context['questions']}
    if not isinstance(items, list) or len(items) != len(originals):
        raise ModelJobError('变种题数量不完整，请重试；没有创建练习任务')
    seen, prompts = set(), set()
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get('base_question_id'), str):
            raise ModelJobError('变种题缺少有效来源')
        key, prompt, reference = item['base_question_id'], item.get('prompt'), item.get('reference_text')
        if key not in originals or key in seen:
            raise ModelJobError('变种题引用了未知或重复的原题')
        if (not isinstance(prompt, str) or not 5 <= len(prompt.strip()) <= 4000
                or not isinstance(reference, str) or not 5 <= len(reference.strip()) <= 12000):
            raise ModelJobError('变种题题干或参考不完整，请重试')
        if prompt.strip() == originals[key]['prompt'].strip() or prompt.strip() in prompts:
            raise ModelJobError('模型重复了原题或返回了重复题目，请重试')
        seen.add(key)
        prompts.add(prompt.strip())
    return items


def generate_variants(connection, plan_id, theme, count, question_type, only_new, request_key, selected_ids=None, client=None,
                      *, owner_token=None):
    if owner_token is None:
        owner_token = runtime_token(connection)
    require_plugin(connection, 'free_practice', expected_token=owner_token)
    if question_type not in {'code', 'theory'} or not 1 <= count <= VARIANT_LIMIT:
        raise ValueError(f'变种题请选择代码或八股，每次生成1至{VARIANT_LIMIT}道')
    spec = {'plan_id': plan_id, 'theme': theme, 'count': count, 'question_type': question_type, 'only_new': only_new}
    previous = _load_idempotent(connection, request_key, 'practice_variants', spec)
    if previous:
        return previous
    context = _variant_input(connection, spec, request_key, selected_ids)
    require_plugin(connection, 'free_practice', expected_token=owner_token)
    if not context['questions']:
        return _empty_variants(connection, spec, request_key, context.get('warnings', []))
    require_input_budget(context)
    response = run_module_job(connection, 'practice_generation', context['source_id'], request_key, client, context)
    items = validate_variants(context, parse_model_json(response['response_text']))
    return _publish_variants(connection, context, items, response['job_id'], request_key, owner_token=owner_token)


@atomic
def _variant_input(connection, spec, request_key, selected_ids):
    key = 'variant-input:' + request_key
    context = _load_idempotent(connection, key, 'variant_input', spec)
    if context is not None:
        return context
    legacy = connection.execute('SELECT r.input_json FROM model_request r JOIN model_job j ON j.id=r.job_id '
                                'WHERE j.business_key=?', ('practice_generation:' + request_key,)).fetchone()
    if legacy:
        context = json.loads(legacy[0])
        if context['spec'] != spec:
            raise ValueError('同一请求标识不能用于不同的变种要求')
    else:
        from app.learning.reference_corrections import attach_corrections
        rows = [dict(row) for row in find_new_originals(connection, '', spec['only_new'], spec['question_type'])
                if selected_ids is None or row['id'] in selected_ids]
        if selected_ids is not None:
            from app.plugins.free_practice.practice_selection import validate_selection_sources
            validate_selection_sources(connection, request_key, rows)
        usable = [row for row in rows if row['reference_text'] and row['reference_text'].strip()]
        chosen = random.sample(usable, min(spec['count'], len(usable)))
        missing_reference = len(rows) - len(usable)
        context = {'source_id': 'variant:' + request_key, 'spec': spec, 'question_type': spec['question_type'],
                   'questions': attach_corrections(connection, chosen),
                   'warnings': [f'{missing_reference} 道候选缺少参考资料，未用于生成。'] if missing_reference else []}
    # This also freezes a too-large selection, so a retry cannot silently draw other sources.
    _save_idempotent(connection, key, 'variant_input', spec, context, datetime.now(UTC).isoformat())
    return context


@atomic
def _empty_variants(connection, spec, request_key, warnings):
    existing = _load_idempotent(connection, request_key, 'practice_variants', spec)
    if existing is not None:
        return existing
    value = {'requested': spec['count'], 'added': 0, 'missing': spec['count'], 'task_ids': [], 'warnings': warnings}
    _save_idempotent(connection, request_key, 'practice_variants', spec, value, datetime.now(UTC).isoformat())
    return value


@atomic
def _publish_variants(connection, context, items, job_id, request_key, *, owner_token):
    require_plugin(connection, 'free_practice', expected_token=owner_token)
    spec = context['spec']
    previous = _load_idempotent(connection, request_key, 'practice_variants', spec)
    if previous:
        return previous
    originals = {q['id']: q for q in context['questions']}
    question_ids = []
    now = datetime.now(UTC).isoformat()
    for item in items:
        original = originals[item['base_question_id']]
        question_id, version, basis = new_id('question'), new_id('version'), new_id('basis')
        connection.execute("INSERT INTO question(id,question_type,source_kind,created_at) VALUES (?,?,'derived',?)",
                           (question_id, spec['question_type'], now))
        connection.execute('INSERT INTO review_basis VALUES (?,?,?,?)', (basis, question_id, 'variant:' + question_id, now))
        connection.execute("INSERT INTO question_version VALUES (?,?,NULL,?,?,?,?,'text_complete',?,'model generated variant',?)",
            (version, question_id, basis, item['prompt'].strip(), item['reference_text'].strip(), original['category_path'], 'variant:' + question_id, now))
        connection.execute('UPDATE question SET current_version_id=? WHERE id=?', (version, question_id))
        connection.execute('INSERT INTO question_derivation VALUES (?,?,?)', (question_id, original['version_id'], job_id))
        connection.execute("INSERT INTO version_resources VALUES (?,?,'[]')", (version, json.dumps(['variant-reference:' + version])))
        question_ids.append(question_id)
    result = add_tasks(connection, spec['plan_id'], question_ids, 'free_practice', 'variant-tasks:' + request_key)
    value = {'requested': spec['count'], 'added': result['added'], 'missing': spec['count'] - result['added'],
             'task_ids': result['created_task_ids'], 'warnings': context.get('warnings', [])}
    _save_idempotent(connection, request_key, 'practice_variants', spec, value, now)
    return value
