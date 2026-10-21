"""Persist a question's classic interview flag without replaying stale changes."""

from datetime import UTC, datetime

from app.core.idempotency import _load_idempotent, _save_idempotent
from app.storage.transactions import atomic


@atomic
def set_classic(connection, question_id, is_classic, expected_is_classic=None, request_key=None):
    payload = {'question_id': question_id, 'is_classic': is_classic,
               'expected_is_classic': expected_is_classic}
    if request_key:
        previous = _load_idempotent(connection, request_key, 'set_classic', payload)
        if previous is not None:
            return previous
    row = connection.execute('SELECT is_classic FROM question WHERE id=?', (question_id,)).fetchone()
    if row is None:
        raise LookupError('题目不存在')
    if expected_is_classic is not None and bool(row['is_classic']) != expected_is_classic:
        raise ValueError('经典标记已在另一页面更改，请重新读取当前状态')
    connection.execute('UPDATE question SET is_classic=? WHERE id=?', (int(is_classic), question_id))
    result = {'is_classic': is_classic}
    if request_key:
        _save_idempotent(connection, request_key, 'set_classic', payload, result,
                         datetime.now(UTC).isoformat())
    return result
