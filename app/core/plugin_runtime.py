"""Fixed effective plugins for each serving lifetime; no business imports."""

from pathlib import Path
from threading import RLock
from uuid import uuid4

from app.core.ownership import register_plugin_ownership
from app.core.plugin_manifest import discover_manifests
from app.core.plugin_registry import build_registry
from app.storage.transactions import transaction

_lock = RLock()
_runtimes = {}
_tokens = {}
_executions = {}
_UNSPECIFIED = object()


class PluginUnavailable(RuntimeError):
    """Work cannot dispatch or adopt a result for an unavailable plugin."""


def database_key(connection):
    return str(Path(connection.execute('PRAGMA database_list').fetchone()[2]).resolve())


def application_registry(connection, root, capabilities):
    manifests = discover_manifests(root)
    desired = {row[0]: bool(row[1]) for row in connection.execute('SELECT plugin_id,desired_enabled FROM plugin_registry')
               if row[0] not in {'core', 'learning'}}
    for manifest in manifests:
        desired.setdefault(manifest.id, True)
    registry = build_registry(manifests, capabilities, desired)
    with transaction(connection):
        for manifest in manifests:
            register_plugin_ownership(connection, manifest)
    return registry


def bind_runtime(connection, registry):
    key = database_key(connection)
    with _lock:
        if key in _runtimes:
            raise PluginUnavailable('同一学习库已有有效模块集合，请关闭重复服务')
        _runtimes[key] = registry
        _tokens[key] = uuid4().hex


def release_runtime(connection):
    with _lock:
        key = database_key(connection)
        _runtimes.pop(key, None)
        _tokens.pop(key, None)


def runtime_for(connection):
    with _lock:
        return _runtimes.get(database_key(connection))


def runtime_token(connection):
    with _lock:
        return _tokens.get(database_key(connection))


def require_plugin(connection, plugin_id, *, expected_token=_UNSPECIFIED):
    registry = runtime_for(connection)
    if expected_token is not _UNSPECIFIED and runtime_token(connection) != expected_token:
        raise PluginUnavailable('模块执行期已结束，迟到结果没有采用；请显式恢复原请求')
    if registry is not None and plugin_id in registry.effective:
        return registry
    if registry is None or plugin_id not in registry.effective:
        raise PluginUnavailable('模块不可用，未执行操作；已有记录和请求保留，请检查模块设置后显式恢复')


def model_task(connection, purpose):
    registry = runtime_for(connection)
    if registry is None or purpose not in registry.model_tasks:
        raise PluginUnavailable('模型工作所属模块不可用，未派发或采用结果；请检查模块设置')
    return registry.model_tasks[purpose]


def execute_model(connection, *args, **kwargs):
    purpose = args[0] if args else kwargs['module']
    model_task(connection, purpose)
    registry = runtime_for(connection)
    return registry.capabilities['core.model'](connection, *args, **kwargs)


def assert_purpose_available(connection, purpose):
    from app.core.ownership import ownership_snapshots
    for plugin_id, snapshot in ownership_snapshots(connection).items():
        if purpose in snapshot['model_purposes']:
            require_plugin(connection, plugin_id)
            model_task(connection, purpose)
            return plugin_id
    raise PluginUnavailable('未知模型purpose，未创建或派发任务')


def remember_execution(connection, purpose, execution_id):
    registry = runtime_for(connection)
    if registry and purpose in registry.model_tasks:
        _executions[execution_id] = runtime_token(connection)


def assert_execution_available(connection, execution_id):
    if execution_id in _executions and runtime_token(connection) != _executions[execution_id]:
        raise PluginUnavailable('模块执行期已结束，迟到模型结果没有采用')
