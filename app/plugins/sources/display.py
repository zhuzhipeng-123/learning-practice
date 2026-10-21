"""Versioned local aliases change presentation without changing source identity."""
from datetime import UTC, datetime

from app.core.idempotency import IdempotencyConflictError, _load_idempotent, _save_idempotent
from app.learning.source_display import source_display
from app.storage.transactions import atomic


@atomic
def save_source_display(connection, source_id, alias, expected_revision, request_key):
    if not isinstance(alias, str) or len(alias) > 100 or type(expected_revision) is not int or expected_revision < 0:
        raise ValueError('名称最多100字符，版本须有效；清空后使用来源标题')
    if not isinstance(request_key, str) or not 1 <= len(request_key) <= 200:
        raise ValueError('保存请求标识无效')
    payload = {'source_id': source_id, 'alias': alias, 'expected_revision': expected_revision}
    saved = _load_idempotent(connection, request_key, 'source_display', payload)
    if saved is not None:
        return saved
    current = source_display(connection, source_id)
    if current['revision'] != expected_revision:
        raise IdempotencyConflictError('名称已在另一页面更新，请读取最新名称后再保存；当前草稿保留')
    alias = alias.strip()
    now = datetime.now(UTC).isoformat()
    if alias != current['alias']:
        connection.execute('INSERT INTO source_display VALUES (?,?,?,?) ON CONFLICT(source_id) DO UPDATE SET '
                           'alias=excluded.alias,revision=excluded.revision,updated_at=excluded.updated_at',
                           (source_id, alias, expected_revision + 1, now))
    result = source_display(connection, source_id)
    _save_idempotent(connection, request_key, 'source_display', payload, result, now)
    return result
