"""Validate the entire declaration graph before importing effective plugin code."""

import importlib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

from app.core.plugin_api import ModelTaskSettings, PluginContext, PluginSpec
from app.core.plugin_manifest import PluginError


@dataclass(frozen=True)
class PluginRegistry:
    manifests: Mapping
    effective: Mapping
    unavailable: Mapping
    capabilities: Mapping
    model_tasks: Mapping
    load_order: tuple[str, ...]

    @property
    def navigation(self):
        return tuple(sorted((item for plugin_id in self.effective
                             for item in self.manifests[plugin_id].navigation),
                            key=lambda item: (item.order, item.path)))


def build_registry(manifests, core_capabilities, desired=None, *, reserved_tables=(), reserved_purposes=()):
    manifests = tuple(manifests)
    providers, by_id = _validate_declarations(manifests, core_capabilities, reserved_tables, reserved_purposes)
    order = _dependency_order(by_id, providers)
    desired = desired if desired is not None else {plugin_id: True for plugin_id in by_id}
    if not isinstance(desired, Mapping) or any(type(value) is not bool for value in desired.values()):
        raise PluginError('desired plugin state must contain booleans')
    capabilities = dict(core_capabilities)
    effective, tasks = {}, {}
    unavailable = {plugin_id: 'plugin code missing' for plugin_id in desired if plugin_id not in by_id}
    for plugin_id in order:
        manifest = by_id[plugin_id]
        reason = _unavailable_reason(manifest, desired, capabilities)
        if reason:
            unavailable[plugin_id] = reason
            continue
        module_name, _, factory_name = manifest.entrypoint.partition(':')
        try:
            module = importlib.import_module(module_name)
        except (ImportError, SyntaxError) as error:
            raise PluginError(f'{plugin_id} could not load its entrypoint') from error
        factory = getattr(module, factory_name, None)
        if not callable(factory):
            raise PluginError(f'{plugin_id} entrypoint is not callable')
        spec = factory(PluginContext(manifest, MappingProxyType(capabilities)))
        _validate_spec(manifest, spec)
        effective[plugin_id] = spec
        capabilities.update(spec.capabilities)
        tasks.update(spec.model_tasks)
    return PluginRegistry(*(MappingProxyType(value) for value in (by_id, effective, unavailable, capabilities, tasks)),
                          tuple(plugin_id for plugin_id in order if plugin_id in effective))


def preview_availability(registry, desired):
    """Resolve next-start declarations without importing or building any plugin."""
    if not isinstance(desired, Mapping) or any(type(value) is not bool for value in desired.values()):
        raise PluginError('desired plugin state must contain booleans')
    manifests = registry.manifests
    declared = {name for manifest in manifests.values() for name in manifest.provides}
    capabilities = set(registry.capabilities) - declared
    providers, _ = _validate_declarations(manifests.values(), capabilities, (), ())
    effective = set()
    unavailable = {plugin_id: 'plugin code missing' for plugin_id in desired if plugin_id not in manifests}
    for plugin_id in _dependency_order(manifests, providers):
        reason = _unavailable_reason(manifests[plugin_id], desired, capabilities)
        if reason:
            unavailable[plugin_id] = reason
        else:
            effective.add(plugin_id)
            capabilities.update(manifests[plugin_id].provides)
    return frozenset(effective), unavailable


def _validate_declarations(manifests, core, reserved_tables, reserved_purposes):
    by_id, providers = {}, {name: None for name in core}
    tables, purposes, navigation, prefixes = set(reserved_tables), set(reserved_purposes), set(), []
    for manifest in manifests:
        if manifest.id in by_id:
            raise PluginError(f'duplicate plugin id: {manifest.id}')
        by_id[manifest.id] = manifest
        for name in manifest.provides:
            if name in providers:
                raise PluginError(f'duplicate capability: {name}')
            providers[name] = manifest.id
        for values, owned, label in ((manifest.owns_tables, tables, 'table owner'),
                                     (manifest.model_purposes, purposes, 'model purpose'),
                                     ((item.path for item in manifest.navigation), navigation, 'navigation path')):
            for value in values:
                if value in owned:
                    raise PluginError(f'duplicate {label}: {value}')
                owned.add(value)
        for prefix in manifest.asset_prefixes:
            if any(prefix == other or prefix.startswith(other + '/') or other.startswith(prefix + '/') for other in prefixes):
                raise PluginError(f'duplicate asset ownership: {prefix}')
            prefixes.append(prefix)
    return providers, by_id


def _dependency_order(manifests, providers):
    order, visiting, visited = [], set(), set()

    def visit(plugin_id):
        if plugin_id in visiting:
            raise PluginError(f'plugin dependency cycle at {plugin_id}')
        if plugin_id in visited:
            return
        visiting.add(plugin_id)
        # Order present optional providers too, without enabling or importing
        # disabled providers. This makes build-time optional lookup deterministic.
        for name in (*manifests[plugin_id].requires, *manifests[plugin_id].optional):
            provider = providers.get(name)
            if provider is not None:
                visit(provider)
        visiting.remove(plugin_id)
        visited.add(plugin_id)
        order.append(plugin_id)

    for plugin_id in sorted(manifests):
        visit(plugin_id)
    return order


def _unavailable_reason(manifest, desired, capabilities):
    if not desired.get(manifest.id, False):
        return 'disabled'
    missing = [name for name in manifest.requires if name not in capabilities]
    if missing:
        return 'missing required capability: ' + ', '.join(missing)
    module_path = manifest.module_path
    if not module_path.is_file():
        return 'entrypoint code missing'
    if not module_path.resolve().is_relative_to(manifest.directory):
        raise PluginError(f'{manifest.id} entrypoint escapes its plugin directory')
    return None


def _validate_spec(manifest, spec):
    from app.core.llm_config import MODULES
    if not isinstance(spec, PluginSpec):
        raise PluginError(f'{manifest.id} must return PluginSpec')
    if set(spec.capabilities) != set(manifest.provides) or any(value is None for value in spec.capabilities.values()):
        raise PluginError(f'{manifest.id} actual capabilities differ from provides')
    if set(spec.model_tasks) != set(manifest.model_purposes) or any(not callable(item) for item in spec.model_tasks.values()):
        raise PluginError(f'{manifest.id} actual model tasks differ from model_purposes')
    if any(not isinstance(getattr(handler, 'settings', None), ModelTaskSettings)
           and (purpose not in MODULES or getattr(handler, 'settings', None) is not None)
           for purpose, handler in spec.model_tasks.items()):
        raise PluginError(f'{manifest.id} invalid declared model settings')
    for name in ('templates', 'static'):
        path = getattr(spec, name)
        if path is not None and (not isinstance(path, Path) or not path.is_dir()
                                 or not path.resolve().is_relative_to(manifest.directory)):
            raise PluginError(f'{manifest.id} {name} directory escapes plugin ownership')
    if spec.startup is not None and not callable(spec.startup):
        raise PluginError(f'{manifest.id} startup hook must be callable')
    for exception, handler in spec.exceptions.items():
        if not isinstance(exception, type) or not issubclass(exception, Exception) or not callable(handler):
            raise PluginError(f'{manifest.id} invalid exception mapping')
