"""Persist next-start module intent; never change a live registry or dispatch work."""
from datetime import UTC, datetime

from app.core.idempotency import IdempotencyConflictError, _load_idempotent, _save_idempotent
from app.core.ownership import NAME, ownership_snapshots
from app.core.plugin_registry import preview_availability
from app.core.plugin_runtime import PluginUnavailable, runtime_for
from app.storage.transactions import atomic

LABELS = {'sources': '题库与来源', 'today': '今日练习', 'free_practice': '自由练习', 'review': '复习库',
          'knowledge_interview': '知识面试', 'assessment': '自动评价与问答核对', 'reflection': '学习复盘', 'wiki': '知识 Wiki',
          'career':'求职档案','career_interview':'项目面试','career_wiki':'知识关联'}
STATUS_LABELS = {'missing_code': '代码缺失，数据保留', 'dependency_blocked': '下次启动缺少必需模块',
                 'pending_disable': '下次启动停用', 'pending_enable': '下次启动启用',
                 'enabled': '已启用', 'disabled': '已停用'}


def _label(plugin_id, registry):
    if plugin_id in LABELS:
        return LABELS[plugin_id]
    manifest = registry.manifests.get(plugin_id)
    return manifest.navigation[0].label if manifest and manifest.navigation else plugin_id


def _job_counts(connection, snapshots):
    result = {}
    for row in connection.execute("SELECT owner_plugin_id,status,COUNT(*) total FROM model_job "
                                  "WHERE status!='complete' GROUP BY owner_plugin_id,status"):
        counts = result.setdefault(row['owner_plugin_id'], {'queued': 0, 'running': 0, 'paused': 0})
        counts[{'pending': 'queued', 'running': 'running'}.get(row['status'], 'paused')] += row['total']
    for table, paused in (('alignment_run', 'recoverable'), ('free_practice_batch', 'interrupted')):
        owner = next((plugin_id for plugin_id, snapshot in snapshots.items() if table in snapshot['owns_tables']), None)
        if owner is None:
            continue
        counts = result.setdefault(owner, {'queued': 0, 'running': 0, 'paused': 0})
        # The two table names are program constants, never restored SQL identifiers.
        for row in connection.execute(f'SELECT status,COUNT(*) total FROM {table} WHERE status IN (?,?,?) GROUP BY status',
                                      ('queued', 'running', paused)):
            counts[{'queued': 'queued', 'running': 'running'}.get(row['status'], 'paused')] += row['total']
    return result


def module_state(connection):
    if connection.in_transaction:
        return _read_state(connection)
    connection.execute('BEGIN')
    try:
        return _read_state(connection)
    finally:
        connection.rollback()


def _read_state(connection):
    registry = runtime_for(connection)
    if registry is None:
        raise PluginUnavailable('当前模块集合尚未初始化，请正常启动应用后重试')
    snapshots = ownership_snapshots(connection)
    rows = {row['plugin_id']: dict(row) for row in connection.execute('SELECT * FROM plugin_registry')
            if row['plugin_id'] not in {'core', 'learning'}}
    desired = {plugin_id: bool(row['desired_enabled']) for plugin_id, row in rows.items()}
    next_enabled, reasons = preview_availability(registry, desired)
    providers = {name: manifest.id for manifest in registry.manifests.values() for name in manifest.provides}
    jobs = _job_counts(connection, snapshots)
    modules = []
    def display_order(item):
        manifest = registry.manifests.get(item[0])
        return (min((entry.order for entry in manifest.navigation), default=100) if manifest else 1000, item[0])
    for plugin_id, row in sorted(rows.items(), key=display_order):
        manifest = registry.manifests.get(plugin_id)
        code_present = bool(manifest and manifest.module_path.is_file())
        effective = plugin_id in registry.effective
        coming = plugin_id in next_enabled
        desired_enabled = desired[plugin_id]
        status = ('missing_code' if not code_present else 'dependency_blocked' if desired_enabled and not coming
                  else 'pending_disable' if effective and not coming else 'pending_enable' if not effective and coming
                  else 'enabled' if effective else 'disabled')
        # Keeping the saved choice has no impact. Only the opposite choice needs a preview.
        impact = {'on': [], 'off': []}
        preview, _ = preview_availability(registry, {**desired, plugin_id: not desired_enabled})
        impact['off' if desired_enabled else 'on'] = [
            {'id': target, 'label': _label(target, registry)}
            for target in sorted(next_enabled - preview) if target != plugin_id]
        optional_dependents = [
            {'id': other.id, 'label': _label(other.id, registry)} for other in registry.manifests.values()
            if manifest and set(manifest.provides) & set(other.optional)]
        modules.append({'id': plugin_id, 'label': _label(plugin_id, registry), 'revision': row['revision'],
                        'version': snapshots[plugin_id]['version'], 'code_present': code_present,
                        'desired_enabled': desired_enabled, 'effective_enabled': effective,
                        'next_enabled': coming, 'restart_required': effective != coming, 'status': status,
                        'status_label': STATUS_LABELS[status],
                        'reason': reasons.get(plugin_id), 'impact': impact, 'optional_dependents': optional_dependents,
                        'required_modules': [{'id': providers[name], 'label': _label(providers[name], registry)}
                                             for name in (manifest.requires if manifest else ()) if name in providers],
                        'jobs': jobs.get(plugin_id, {'queued': 0, 'running': 0, 'paused': 0}),
                        'saved_tables': len(snapshots[plugin_id]['owns_tables']),
                        'saved_assets': connection.execute('SELECT COUNT(*) FROM plugin_asset WHERE plugin_id=?', (plugin_id,)).fetchone()[0]})
    return {'modules': modules, 'restart_required': set(registry.effective) != set(next_enabled),
            'unowned_jobs': sum(jobs.get(None, {}).values())}


@atomic
def save_module_state(connection, plugin_id, desired_enabled, expected_revision, request_key):
    if not isinstance(plugin_id, str) or not NAME.fullmatch(plugin_id) or plugin_id in {'core', 'learning'}:
        raise ValueError('常驻学习保护、设置和备份不能停用')
    if type(desired_enabled) is not bool or type(expected_revision) is not int or expected_revision < 1:
        raise ValueError('模块状态或版本无效，请重新读取设置')
    if not isinstance(request_key, str) or not 1 <= len(request_key) <= 200:
        raise ValueError('保存请求标识无效，请重新保存')
    payload = {'plugin_id': plugin_id, 'desired_enabled': desired_enabled, 'expected_revision': expected_revision}
    previous = _load_idempotent(connection, request_key, 'module_state', payload)
    if previous is not None:
        return previous
    row = connection.execute('SELECT * FROM plugin_registry WHERE plugin_id=?', (plugin_id,)).fetchone()
    if row is None:
        raise ValueError('没有已登记的模块，请重新读取设置')
    if row['revision'] != expected_revision:
        raise IdempotencyConflictError('模块设置已在另一页面更新，请读取最新状态后再保存；当前选择已保留')
    revision = expected_revision
    if bool(row['desired_enabled']) != desired_enabled:
        revision += 1
        connection.execute('UPDATE plugin_registry SET desired_enabled=?,revision=? WHERE plugin_id=?',
                           (int(desired_enabled), revision, plugin_id))
    current = next(item for item in module_state(connection)['modules'] if item['id'] == plugin_id)
    result = {name: current[name] for name in ('id', 'desired_enabled', 'effective_enabled', 'revision', 'restart_required')}
    _save_idempotent(connection, request_key, 'module_state', payload, result, datetime.now(UTC).isoformat())
    return result


def unavailable_link(path, registry):
    """Recognize durable entry links without importing disabled workflow code."""
    if registry is None:
        return None
    pages = {'/sources': 'sources', '/free-practice': 'free_practice', '/review': 'review',
             '/wiki': 'wiki', '/history': 'review', '/interview': 'knowledge_interview', '/reflections': 'reflection',
             '/career': 'career', '/career/interviews':'career_interview','/career/knowledge-links':'career_wiki'}
    pages.update({entry.path: manifest.id for manifest in registry.manifests.values() for entry in manifest.navigation})
    owner = next((plugin_id for link, plugin_id in sorted(pages.items(), key=lambda item: -len(item[0]))
                  if path == link or (link != '/' and path.startswith(link + '/') and not path.startswith('/interview/'))), None)
    if path.startswith('/static/plugins/'):
        owner = path.split('/')[3]
    if path.startswith('/api/'):
        import re
        patterns = (
            ('career_wiki', r'/api/career/knowledge-links(?:/|$)'),
            ('career_interview', r'/api/career/interviews(?:/|$)'),
            ('career', r'/api/career(?:/|$)'),
            ('wiki', r'/api/wiki(?:/|$)'),
            ('sources', r'/api/(?:sources(?:/|$)|source-status$|alignment-requests/|candidates/)'),
            ('today', r'/api/(?:plans(?:/|$)|practice/(?:current|restore)$)'),
            ('free_practice', r'/api/free-practice(?:/|$)'),
            ('review', r'/api/questions/[^/]+/start-review$'),
            ('assessment', r'/api/(?:model-jobs/[^/]+/run|attempts/[^/]+/reevaluate)$'),
            ('reflection', r'/api/reflections(?:/|$)'),
            ('knowledge_interview', r'/api/interviews(?:/|$)'),
        )
        if re.fullmatch(r'/api/interviews/[^/]+/(?:dialogue|reference)', path):
            return None
        owner = next((plugin_id for plugin_id, pattern in patterns if re.match(pattern, path)), None)
    if owner and owner not in registry.effective and (owner in registry.unavailable or owner in registry.manifests):
        return {'id': owner, 'label': _label(owner, registry)}
    return None
