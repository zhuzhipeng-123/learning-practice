"""Read plugin declarations without executing plugin or sibling code."""

import json
import re
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from app.core.ownership import safe_relative_path


class PluginError(RuntimeError):
    """A plugin declaration or assembly contract is invalid."""


IDENTIFIER = re.compile(r'[a-z][a-z0-9_]{0,62}\Z')
CAPABILITY = re.compile(r'[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)+\Z')
VERSION = re.compile(r'[0-9]+\.[0-9]+\.[0-9]+(?:[-+][A-Za-z0-9.-]+)?\Z')
FIELDS = {'id', 'version', 'contract_version', 'entrypoint', 'provides', 'requires', 'optional',
          'owns_tables', 'asset_prefixes', 'model_purposes', 'navigation'}


@dataclass(frozen=True)
class Navigation:
    path: str
    label: str
    order: int
    section: str = 'primary'


@dataclass(frozen=True)
class PluginManifest:
    id: str
    version: str
    entrypoint: str
    provides: tuple[str, ...]
    requires: tuple[str, ...]
    optional: tuple[str, ...]
    owns_tables: tuple[str, ...]
    asset_prefixes: tuple[str, ...]
    model_purposes: tuple[str, ...]
    navigation: tuple[Navigation, ...]
    directory: Path
    contract_version: int = 1

    @property
    def module_path(self):
        module = self.entrypoint.partition(':')[0].split('.')[3:]
        stem = self.directory.joinpath(*module)
        source = stem.with_suffix('.py')
        return source if source.is_file() else stem / '__init__.py'


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise PluginError(f'duplicate JSON field: {key}')
        result[key] = value
    return result


def discover_manifests(root: Path) -> tuple[PluginManifest, ...]:
    if not root.is_dir():
        return ()
    paths = sorted(root.glob('*/plugin.json'))
    if any(not path.resolve().is_relative_to(root.resolve()) for path in paths):
        raise PluginError('plugin declaration escapes the plugin root')
    return tuple(read_manifest(path) for path in paths)


def read_manifest(path: Path) -> PluginManifest:
    if path.stat().st_size > 65_536:
        raise PluginError('plugin manifest exceeds 64 KiB')
    try:
        value = json.loads(path.read_text(encoding='utf-8'), object_pairs_hook=_unique_pairs)
    except (ValueError, UnicodeError) as error:
        raise PluginError(f'invalid plugin manifest: {path.parent.name}') from error
    if not isinstance(value, dict) or set(value) != FIELDS:
        raise PluginError('plugin manifest fields do not match contract version 1')
    plugin_id = value['id']
    if (not isinstance(plugin_id, str) or not IDENTIFIER.fullmatch(plugin_id)
            or plugin_id in {'core', 'learning'} or path.parent.name != plugin_id):
        raise PluginError('plugin id must match its directory and must not claim core or learning')
    if type(value['contract_version']) is not int or value['contract_version'] != 1:
        raise PluginError('only plugin contract version 1 is supported')
    if not isinstance(value['version'], str) or not VERSION.fullmatch(value['version']):
        raise PluginError('plugin version must be a semantic version string')
    entrypoint = value['entrypoint']
    pattern = rf'app\.plugins\.{plugin_id}\.[a-zA-Z_]\w*(?:\.[a-zA-Z_]\w*)*:[a-zA-Z_]\w*'
    if not isinstance(entrypoint, str) or not re.fullmatch(pattern, entrypoint):
        raise PluginError('entrypoint must belong to this app.plugins directory')
    lists = {name: _names(value[name], CAPABILITY if name in {'provides', 'requires', 'optional'}
                         else IDENTIFIER, name)
             for name in ('provides', 'requires', 'optional', 'owns_tables', 'model_purposes')}
    if set(lists['requires']) & set(lists['optional']):
        raise PluginError('a required capability cannot also be optional')
    prefixes = _asset_prefixes(value['asset_prefixes'], plugin_id)
    navigation = _navigation(value['navigation'])
    return PluginManifest(plugin_id, value['version'], entrypoint, **lists,
                          asset_prefixes=prefixes, navigation=navigation, directory=path.parent.resolve())


def _names(value, pattern, label):
    if (not isinstance(value, list) or any(not isinstance(item, str) or not pattern.fullmatch(item) for item in value)
            or len(value) != len(set(value))):
        raise PluginError(f'invalid or duplicate {label}')
    return tuple(value)


def _asset_prefixes(value, plugin_id):
    if not isinstance(value, list):
        raise PluginError('asset_prefixes must be a list')
    result = []
    for prefix in value:
        if (not isinstance(prefix, str) or '\\' in prefix or '\x00' in prefix
                or not prefix or prefix.startswith('/') or ':' in prefix):
            raise PluginError('invalid asset prefix')
        normalized = prefix.rstrip('/')
        path = PurePosixPath(normalized)
        if (not safe_relative_path(normalized) or not path.parts or path.parts[0] != plugin_id
                or any(part in {'.', '..'} for part in prefix.split('/'))
                or path.as_posix() != normalized):
            raise PluginError('asset prefix must be canonical and owned by its plugin')
        if any(normalized.casefold() == other.casefold() or normalized.startswith(other + '/') or other.startswith(normalized + '/')
               for other in result):
            raise PluginError('overlapping asset prefixes')
        result.append(normalized)
    return tuple(result)


def _navigation(value):
    if not isinstance(value, list):
        raise PluginError('navigation must be a list')
    result = []
    for item in value:
        if (not isinstance(item, dict) or not {'path', 'label', 'order'} <= set(item)
                or set(item) - {'path', 'label', 'order', 'section'}
                or not isinstance(item['path'], str) or not re.fullmatch(r'/(?:[a-zA-Z0-9_-]+/?)*', item['path'])
                or not isinstance(item['label'], str) or not item['label'].strip() or len(item['label']) > 100
                or type(item['order']) is not int
                or item.get('section', 'primary') not in ('primary', 'secondary')):
            raise PluginError('invalid navigation item')
        result.append(Navigation(**item))
    if len({item.path for item in result}) != len(result):
        raise PluginError('duplicate navigation path')
    return tuple(result)
