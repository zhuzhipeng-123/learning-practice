"""Read public theory wording and recover a confirmed design without reallocating."""
import json
from datetime import UTC, datetime

from app.core.idempotency import _load_idempotent, _save_idempotent
from app.core.llm_config import agnes_configured
from app.learning.theory_design_contract import question_before_answer, topic_question
from app.learning.theory_design_dispatch import design_worker
from app.learning.theory_design_timing import TIMEOUT_CODE, TIMEOUT_MESSAGE, design_wait_ms
from app.storage.transactions import atomic

RETRYABLE = {'queued', 'failed', 'interrupted', 'cancelled'}


def _task_designs(connection, task_ids):
    return connection.execute(
        "SELECT t.id AS task_id,t.status AS task_status,d.id AS design_id,d.status,d.output_hash,d.public_json,d.coverage_status,"
        "d.generation_job_id,d.error_code,d.error_message,d.updated_at,"
        "CASE WHEN a.id IS NOT NULL THEN coalesce(s.presentation,'original') END AS presentation,"
        "EXISTS(SELECT 1 FROM interview_session i WHERE i.task_id=t.id AND i.status='active') AS interviewing "
        'FROM task t LEFT JOIN theory_task_design d ON d.task_id=t.id '
        'LEFT JOIN attempt a ON a.rowid=(SELECT rowid FROM attempt WHERE task_id=t.id ORDER BY '
        '(submitted_at IS NULL) DESC,rowid DESC LIMIT 1) '
        'LEFT JOIN theory_attempt_state s ON s.attempt_id=a.id '
        'WHERE t.id IN (SELECT value FROM json_each(?))', (json.dumps(task_ids),),
    )


def _task_design(connection, task_id):
    row = _task_designs(connection, [task_id]).fetchone()
    if row is None:
        raise LookupError('练习任务不存在')
    return row


def _retry_at(connection):
    row = connection.execute(
        "SELECT retry_at FROM provider_cooldown WHERE provider='agnes' AND julianday(retry_at)>julianday(?)",
        (datetime.now(UTC).isoformat(),),
    ).fetchone()
    return row[0] if row else None


def _public_design(row):
    if row['status'] != 'ready' or row['task_status'] == 'cancelled' or row['presentation'] == 'original':
        return None
    value = json.loads(row['public_json'])
    return {'format_version': value['format_version'], 'shared_context': value['shared_context'],
            'scope_note': '本次练习只覆盖原题的一部分。' if row['coverage_status'] == 'partial' else '',
            'parts': [{'key': part['key'], 'question': part['question']} for part in value['parts']]}


def _can_continue(row):
    return row['task_status'] == 'pending' and not row['presentation'] and not row['interviewing']


def card_designs(connection, tasks):
    active = {task['id']: task for task in tasks if task['question_type'] == 'theory'
              and task['status'] in {'pending', 'in_progress'}}
    if not active:
        return {}
    cards = {}
    for row in _task_designs(connection, list(active)):
        public = _public_design(row)
        prompt = active[row['task_id']]['prompt']
        fallback = topic_question(prompt) or question_before_answer(prompt)
        status = row['status']
        if design_wait_ms(row) == 0:
            status = 'failed'
        waiting = status in {'queued', 'running'} and not row['error_code']
        if row['presentation'] == 'original':
            message = '本次沿用原题作答'
        elif public:
            count = len(public['parts'])
            message = f'已整理 · {count} 个小问' if count > 1 else '已整理'
        elif waiting:
            message = '正在整理问法'
        elif status in {'failed', 'interrupted', 'cancelled'} or (status == 'queued' and row['error_code']):
            message = '问法整理未完成 · 可按原题练习'
        elif row['error_code'] == 'original_kept':
            message = '模型已检查 · 保留原题'
        elif row['error_code'] == 'source_unavailable':
            message = '参考材料暂不支持整理 · 可按原题练习'
        elif status in {'skipped', 'insufficient'}:
            message = '暂按原题作答'
        else:
            message = ''
        if public or message or fallback:
            cards[row['task_id']] = {
                'question': public['parts'][0]['question'] if public else fallback,
                'status': message,
                'pending': not row['presentation'] and waiting,
            }
    return cards


def read_design_state(connection, task_id):
    row = _task_design(connection, task_id)
    available = design_worker(connection) is not None and agnes_configured()
    status = row['status'] or 'original'
    if row['design_id'] and row['task_status'] == 'cancelled':
        status = 'cancelled'
    wait_ms = design_wait_ms(row) if status != 'cancelled' else None
    expired = wait_ms == 0
    if expired:
        status = 'failed'
    public = _public_design(row) if row['design_id'] else None
    retryable = bool(available and status in RETRYABLE and row['generation_job_id'] and _can_continue(row)
                     and row['status'] != 'running')
    retry_at = _retry_at(connection) if retryable else None
    return {'design_id': row['design_id'], 'status': status, 'task_status': row['task_status'],
            'presentation': row['presentation'] if row['design_id'] else 'original',
            'available': available, 'can_retry': retryable and retry_at is None, 'retry_at': retry_at,
            'error_code': TIMEOUT_CODE if expired else row['error_code'],
            'error_message': TIMEOUT_MESSAGE if expired else row['error_message'],
            **({'wait_ms': wait_ms} if wait_ms is not None else {}),
            'public': public, 'output_hash': row['output_hash'] if public else None,
            'coverage_status': row['coverage_status'] if public else None}


@atomic
def request_design_retry(connection, task_id, design_id, request_key):
    """Confirm one retry. Only an existing queued intent may be dispatched again."""
    payload = {'task_id': task_id, 'expected_design_id': design_id}
    previous = _load_idempotent(connection, request_key, 'theory_design_retry', payload)
    row = _task_design(connection, task_id)
    if row['design_id'] != design_id:
        raise ValueError('原整理任务已变化，请刷新练习')
    available = design_worker(connection) is not None and agnes_configured()
    if previous:
        return available and row['status'] == 'queued' and _can_continue(row)
    if row['status'] not in {'ready', 'insufficient'}:
        if not _can_continue(row):
            raise ValueError('原任务已开始、完成或移出，保留当时的问法')
        if not row['generation_job_id'] or not available:
            raise ValueError('当前整理不可恢复，仍可使用原题')
        if _retry_at(connection):
            raise ValueError('模型服务暂时限流，请在等待时间结束后继续')
        expired = design_wait_ms(row) == 0
        if row['status'] == 'running' and expired:
            raise ValueError(TIMEOUT_MESSAGE)
        if row['status'] in {'failed', 'interrupted', 'cancelled'} or expired:
            connection.execute(
                "UPDATE theory_task_design SET status='queued',error_code=NULL,error_message=NULL,updated_at=? WHERE id=?",
                (datetime.now(UTC).isoformat(), design_id),
            )
    _save_idempotent(connection, request_key, 'theory_design_retry', payload,
                     {'design_id': design_id}, datetime.now(UTC).isoformat())
    return row['status'] in RETRYABLE
