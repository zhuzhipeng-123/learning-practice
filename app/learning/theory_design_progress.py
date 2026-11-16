"""Read and save part progress without completing the parent task."""
import json
from datetime import UTC, datetime

from app.core.idempotency import _load_idempotent, _save_idempotent
from app.learning.theory_attempt_binding import TheoryBindingConflict
from app.learning.theory_design_answers import validate_progress
from app.storage.transactions import atomic


def load_guided_attempt(connection, task_id, design_id=None):
    row = connection.execute(
        "SELECT s.*,a.entry_mode,a.question_version_id,d.public_json,d.coverage_status "
        "FROM attempt a JOIN task t ON t.id=a.task_id "
        "JOIN theory_attempt_state s ON s.attempt_id=a.id AND s.presentation='guided' "
        "JOIN theory_task_design d ON d.id=s.design_id AND d.task_id=t.id "
        "AND d.question_version_id=a.question_version_id AND a.question_version_id=t.question_version_id "
        "AND d.output_hash=s.output_hash "
        "WHERE t.id=? AND t.status='in_progress' AND a.submitted_at IS NULL AND s.finalized_at IS NULL",
        (task_id,),
    ).fetchone()
    if row is None or (design_id is not None and row['design_id'] != design_id):
        raise TheoryBindingConflict('找不到这次未提交的分题作答，请刷新后继续')
    return row


def read_design_progress(connection, task_id):
    row = load_guided_attempt(connection, task_id)
    return {'design_id': row['design_id'], 'output_hash': row['output_hash'],
            'revision': row['revision'], 'answers': json.loads(row['answers_json']),
            'note': row['draft_note'] or ''}


def validate_design_progress(row, expected_revision, progress, *, final=False):
    if row['revision'] != expected_revision:
        raise TheoryBindingConflict('已有更新的分题进度，请先读取最新内容；本地输入仍保留')
    keys = [part['key'] for part in json.loads(row['public_json'])['parts']]
    return validate_progress(progress, keys, final=final)


@atomic
def save_design_progress(connection, task_id, design_id, expected_revision, progress, request_key):
    payload = {'task_id': task_id, 'design_id': design_id, 'expected_revision': expected_revision,
               'progress': progress}
    previous = _load_idempotent(connection, request_key, 'theory_design_draft', payload)
    if previous:
        return previous
    row = load_guided_attempt(connection, task_id, design_id)
    parsed, _ = validate_design_progress(row, expected_revision, progress)
    now = datetime.now(UTC).isoformat()
    connection.execute(
        'UPDATE theory_attempt_state SET answers_json=?,draft_note=?,revision=revision+1,updated_at=? '
        'WHERE attempt_id=? AND revision=?',
        (json.dumps(parsed.model_dump()['answers'], ensure_ascii=False), parsed.note, now,
         row['attempt_id'], expected_revision),
    )
    result = {'design_id': design_id, 'revision': expected_revision + 1}
    _save_idempotent(connection, request_key, 'theory_design_draft', payload, result, now)
    return result
