import ast
import importlib
import json
import shutil
import sys
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi import APIRouter, FastAPI
from fastapi.templating import Jinja2Templates
from fastapi.testclient import TestClient

import app.plugins
from app.core.plugin_api import PluginContext, PluginSpec
from app.core.plugin_assembly import install_plugins, start_plugins
from app.core.plugin_manifest import PluginError, discover_manifests, read_manifest
from app.core.plugin_registry import build_registry

FIXTURES = Path(__file__).parent / 'fixtures' / 'plugins'


@pytest.fixture
def plugin_root(tmp_path, monkeypatch):
    resident_plugins = {path.parent.name for path in Path(app.plugins.__file__).parent.glob('*/plugin.json')}
    root = tmp_path / 'plugins'
    shutil.copytree(FIXTURES, root)
    monkeypatch.setattr(app.plugins, '__path__', [str(root)])
    for name in list(sys.modules):
        if name.startswith('app.plugins.') and name.split('.')[2] not in resident_plugins:
            monkeypatch.delitem(sys.modules, name)
    importlib.invalidate_caches()
    yield root
    for name in list(sys.modules):
        if name.startswith('app.plugins.') and name.split('.')[2] not in resident_plugins:
            sys.modules.pop(name)
    importlib.invalidate_caches()


def declaration(root, plugin_id, **changes):
    directory = root / plugin_id
    directory.mkdir(exist_ok=True)
    value = {'id': plugin_id, 'version': '0.1.0', 'contract_version': 1,
             'entrypoint': f'app.plugins.{plugin_id}.plugin:build_plugin',
             'provides': [plugin_id + '.public'], 'requires': [], 'optional': [],
             'owns_tables': [], 'asset_prefixes': [], 'model_purposes': [], 'navigation': []}
    value.update(changes)
    path = directory / 'plugin.json'
    path.write_text(json.dumps(value), encoding='utf-8')
    return path


def test_sample_contributes_route_template_static_capability_and_fake_model(plugin_root):
    service = FastAPI()
    templates = Jinja2Templates(directory=plugin_root)
    manifests = discover_manifests(plugin_root)
    registry = build_registry(manifests, {'core.templates': templates})
    install_plugins(service, registry, templates)
    with TestClient(service) as client:
        page = client.get('/sample')
        assert page.status_code == 200 and 'Local sample plugin' in page.text
        assert client.get('/static/plugins/sample/sample.js').text.startswith('document.')
    assert registry.capabilities['sample.public']() == 'sample capability'
    assert registry.model_tasks['sample_question'](None, {'question': 'How?'}, '{"answer":"fake: How?"}') == 'fake: How?'
    assert registry.navigation[0].path == '/sample'
    assert registry.navigation[0].section == 'primary'
    assert registry.load_order == ('sample',)
    with pytest.raises(TypeError):
        registry.effective['another'] = PluginSpec()


@pytest.mark.parametrize('change', [
    {'id': 'other'}, {'contract_version': 2}, {'contract_version': True}, {'version': 1},
    {'entrypoint': 'os:system'}, {'entrypoint': 'app.plugins.other.plugin:build_plugin'},
    {'provides': ['sample.public', 'sample.public']}, {'requires': 'core.db'},
    {'optional': ['core.db'], 'requires': ['core.db']}, {'owns_tables': ['x; DROP TABLE task']},
    {'asset_prefixes': ['../outside']}, {'asset_prefixes': ['other/data']},
    {'asset_prefixes': ['sample', 'sample/resumes']}, {'model_purposes': ['bad purpose']},
    {'navigation': [{'path': '//remote.test', 'label': 'Bad', 'order': 1}]},
    {'navigation': [{'path': '/bad', 'label': 'Bad', 'order': 1, 'section': 'hidden'}]},
    {'navigation': [{'path': '/bad', 'label': 'Bad', 'order': 1, 'section': None}]},
    {'navigation': [{'path': '/bad', 'label': 'Bad', 'order': 1, 'extra': 'secondary'}]},
])
def test_malformed_declaration_is_rejected_before_any_import(plugin_root, monkeypatch, change):
    path = declaration(plugin_root, 'invalid', **change)
    monkeypatch.setattr('app.core.plugin_registry.importlib.import_module',
                        lambda *args: pytest.fail('invalid declarations must not import code'))
    with pytest.raises(PluginError):
        build_registry(discover_manifests(plugin_root), {})
    assert path.is_file()


def test_duplicate_json_field_is_not_silently_overwritten(plugin_root):
    path = plugin_root / 'sample' / 'plugin.json'
    path.write_text('{"id":"sample","id":"another"}', encoding='utf-8')
    with pytest.raises(PluginError, match='duplicate JSON field'):
        read_manifest(path)


def test_secondary_navigation_is_declarative_and_disabled_modules_stay_absent(plugin_root):
    from starlette.requests import Request

    from app.core.pages import page_context

    path = plugin_root / 'sample' / 'plugin.json'
    manifest = json.loads(path.read_text(encoding='utf-8'))
    manifest['navigation'][0]['section'] = 'secondary'
    path.write_text(json.dumps(manifest), encoding='utf-8')
    service = FastAPI()
    templates = Jinja2Templates(directory=plugin_root)
    request = Request({'type': 'http', 'method': 'GET', 'path': '/', 'app': service})
    service.state.plugins = build_registry(discover_manifests(plugin_root), {'core.templates': templates})
    context = page_context(request)
    assert context['navigation'] == [('/', '模块入口')]
    assert context['secondary_navigation'] == [('/sample', 'Sample'), (f"/days/{context['page_day']}", '今日记录'), ('/settings', '设置与备份')]
    service.state.plugins = build_registry(discover_manifests(plugin_root), {}, desired={'sample': False})
    context = page_context(request)
    assert all(path != '/sample' for path, _ in [*context['navigation'], *context['secondary_navigation']])


@pytest.mark.parametrize('ownership,values', [
    ('provides', ['shared.public']), ('owns_tables', ['shared_table']),
    ('model_purposes', ['shared_model']),
    ('navigation', [{'path': '/shared', 'label': 'Shared', 'order': 1}]),
])
def test_global_duplicates_are_rejected_even_for_disabled_plugins(plugin_root, monkeypatch, ownership, values):
    declaration(plugin_root, 'first', **{ownership: values})
    declaration(plugin_root, 'second', **{ownership: values})
    monkeypatch.setattr('app.core.plugin_registry.importlib.import_module',
                        lambda *args: pytest.fail('conflicts must be rejected before imports'))
    with pytest.raises(PluginError, match='duplicate'):
        build_registry(discover_manifests(plugin_root), {}, desired={})


def test_missing_required_and_disabled_code_never_import(plugin_root, monkeypatch):
    declaration(plugin_root, 'needs_sample', requires=['sample.public'])
    (plugin_root / 'needs_sample' / 'plugin.py').write_text("raise RuntimeError('must not import')")
    monkeypatch.setattr('app.core.plugin_registry.importlib.import_module',
                        lambda *args: pytest.fail('unavailable plugins must not import code'))
    registry = build_registry(discover_manifests(plugin_root), {},
                              {'sample': False, 'needs_sample': True})
    assert registry.unavailable['sample'] == 'disabled'
    assert 'sample.public' in registry.unavailable['needs_sample']
    assert not registry.effective


def test_cycle_is_a_configuration_error_before_import(plugin_root):
    declaration(plugin_root, 'first', requires=['second.public'])
    declaration(plugin_root, 'second', requires=['first.public'])
    with pytest.raises(PluginError, match='cycle'):
        build_registry(discover_manifests(plugin_root), {})


def test_required_order_and_optional_lookup_have_no_sibling_imports(plugin_root):
    declaration(plugin_root, 'first', requires=['second.public'], optional=['absent.public'])
    declaration(plugin_root, 'second')
    for name, source in {
        'first': "return PluginSpec(capabilities={'first.public': lambda: context.capability('second.public')()})",
        'second': "return PluginSpec(capabilities={'second.public': lambda: 'from provider'})",
    }.items():
        (plugin_root / name / 'plugin.py').write_text(
            'from app.core.plugin_api import PluginSpec\ndef build_plugin(context):\n    ' + source + '\n')
    registry = build_registry(discover_manifests(plugin_root), {})
    assert registry.load_order == ('second', 'first')
    assert registry.capabilities['first.public']() == 'from provider'
    context = PluginContext(registry.manifests['first'], registry.capabilities)
    assert context.capability('absent.public') is None
    with pytest.raises(PluginError, match='did not declare'):
        context.capability('sample.public')


def test_present_optional_capability_is_available_during_build(plugin_root):
    declaration(plugin_root, 'first', optional=['second.public'])
    declaration(plugin_root, 'second')
    (plugin_root / 'first' / 'plugin.py').write_text(
        "from app.core.plugin_api import PluginSpec\ndef build_plugin(context):\n"
        "    return PluginSpec(capabilities={'first.public': context.capability('second.public')})\n")
    (plugin_root / 'second' / 'plugin.py').write_text(
        "from app.core.plugin_api import PluginSpec\ndef build_plugin(context):\n"
        "    return PluginSpec(capabilities={'second.public': 'available'})\n")
    registry = build_registry(discover_manifests(plugin_root), {}, {'first': True, 'second': True})
    assert registry.capabilities['first.public'] == 'available'


def test_package_entrypoint_is_supported_inside_owned_directory(plugin_root):
    path = plugin_root / 'sample' / 'plugin.json'
    value = json.loads(path.read_text())
    value['entrypoint'] = 'app.plugins.sample.handlers:build_plugin'
    path.write_text(json.dumps(value))
    package = path.parent / 'handlers'
    package.mkdir()
    (package / '__init__.py').write_text(
        "from app.core.plugin_api import PluginSpec\nfrom app.plugins.sample.plugin import SampleQuestion\ndef build_plugin(context):\n"
        "    return PluginSpec(capabilities={'sample.public': 'package'},"
        " model_tasks={'sample_question': SampleQuestion()})\n")
    registry = build_registry(discover_manifests(plugin_root), {'core.templates': object()})
    assert registry.capabilities['sample.public'] == 'package'


def test_disabled_optional_provider_is_not_imported(plugin_root, monkeypatch):
    path = declaration(plugin_root, 'consumer', optional=['sample.public'])
    (path.parent / 'plugin.py').write_text(
        "from app.core.plugin_api import PluginSpec\ndef build_plugin(context):\n"
        "    assert context.capability('sample.public') is None\n"
        "    return PluginSpec(capabilities={'consumer.public': 'independent'})\n")
    original = importlib.import_module
    imported = []

    def load(name):
        imported.append(name)
        return original(name)

    monkeypatch.setattr('app.core.plugin_registry.importlib.import_module', load)
    registry = build_registry(discover_manifests(plugin_root), {}, {'consumer': True, 'sample': False})
    assert registry.capabilities['consumer.public'] == 'independent'
    assert imported == ['app.plugins.consumer.plugin']


def test_optional_cycle_is_an_explicit_configuration_error(plugin_root):
    declaration(plugin_root, 'first', optional=['second.public'])
    declaration(plugin_root, 'second', optional=['first.public'])
    with pytest.raises(PluginError, match='cycle'):
        build_registry(discover_manifests(plugin_root), {})


@pytest.mark.parametrize('problem', ['capabilities', 'purpose', 'resource', 'missing_spec'])
def test_returned_contributions_must_match_declaration(plugin_root, monkeypatch, problem):
    manifest = read_manifest(plugin_root / 'sample' / 'plugin.json')
    handler = importlib.import_module('app.plugins.sample.plugin').SampleQuestion()
    spec = PluginSpec(capabilities={'sample.public': object()}, model_tasks={'sample_question': handler})
    if problem == 'capabilities':
        spec = replace(spec, capabilities={'wrong.public': object()})
    elif problem == 'purpose':
        spec = replace(spec, model_tasks={'wrong_purpose': lambda: None})
    elif problem == 'resource':
        spec = replace(spec, static=plugin_root.parent)
    else:
        spec = object()
    monkeypatch.setattr('app.core.plugin_registry.importlib.import_module',
                        lambda *args: type('Module', (), {'build_plugin': staticmethod(lambda context: spec)}))
    with pytest.raises(PluginError):
        build_registry([manifest], {'core.templates': object()})


def test_route_conflict_is_detected_before_partial_install(plugin_root):
    templates = Jinja2Templates(directory=plugin_root)
    registry = build_registry(discover_manifests(plugin_root), {'core.templates': templates})
    service = FastAPI()
    router = APIRouter(prefix='/sample')

    @router.get('')
    def existing():
        return {'existing': True}

    service.include_router(router)
    before = list(service.routes)
    with pytest.raises(PluginError, match='duplicate route'):
        install_plugins(service, registry, templates)
    assert service.routes == before
    assert not hasattr(service.state, 'plugins')


def test_duplicate_plugin_id_and_reserved_ownership_are_rejected(plugin_root):
    manifest = read_manifest(plugin_root / 'sample' / 'plugin.json')
    with pytest.raises(PluginError, match='duplicate plugin id'):
        build_registry([manifest, manifest], {})
    with pytest.raises(PluginError, match='duplicate model purpose'):
        build_registry([manifest], {}, reserved_purposes={'sample_question'})


def test_missing_code_and_its_dependents_are_diagnosed_without_import(plugin_root):
    declaration(plugin_root, 'provider')
    declaration(plugin_root, 'dependent', requires=['provider.public'])
    registry = build_registry(discover_manifests(plugin_root), {},
                              {'provider': True, 'dependent': True, 'removed': True})
    assert registry.unavailable['provider'] == 'entrypoint code missing'
    assert 'provider.public' in registry.unavailable['dependent']
    assert registry.unavailable['removed'] == 'plugin code missing'


def test_startup_hooks_are_explicit_and_install_is_single_use(plugin_root, monkeypatch):
    templates = Jinja2Templates(directory=plugin_root)
    manifest = read_manifest(plugin_root / 'sample' / 'plugin.json')
    calls = []
    handler = importlib.import_module('app.plugins.sample.plugin').SampleQuestion()
    spec = PluginSpec(capabilities={'sample.public': object()},
                      model_tasks={'sample_question': handler}, startup=calls.append)
    monkeypatch.setattr('app.core.plugin_registry.importlib.import_module',
                        lambda *args: type('Module', (), {'build_plugin': staticmethod(lambda context: spec)}))
    registry = build_registry([manifest], {'core.templates': templates})
    service = FastAPI()
    install_plugins(service, registry, templates)
    assert calls == []
    start_plugins(registry, 'isolated startup context')
    assert calls == ['isolated startup context']
    with pytest.raises(PluginError, match='already installed'):
        install_plugins(service, registry, templates)


def test_new_model_purpose_without_settings_is_rejected_before_install(plugin_root, monkeypatch):
    manifest = read_manifest(plugin_root / 'sample' / 'plugin.json')
    spec = PluginSpec(capabilities={'sample.public': object()}, model_tasks={'sample_question': lambda: None})
    monkeypatch.setattr('app.core.plugin_registry.importlib.import_module',
                        lambda *args: type('Module', (), {'build_plugin': staticmethod(lambda context: spec)}))
    with pytest.raises(PluginError, match='model settings'):
        build_registry([manifest], {'core.templates': object()})


def test_manifest_edits_change_the_runtime_signature(tmp_path):
    from app.services.runtime_state import source_signature

    path = tmp_path / 'plugin.json'
    path.write_text('{"version":"0.1.0"}')
    before = source_signature(tmp_path)
    path.write_text('{"version":"0.2.0"}')
    assert source_signature(tmp_path) != before


def test_core_has_no_static_plugin_imports():
    for path in (Path(__file__).parents[1] / 'app' / 'core').rglob('*.py'):
        for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
            if isinstance(node, ast.ImportFrom):
                assert not (node.module or '').startswith('app.plugins.'), path
            elif isinstance(node, ast.Import):
                assert all(not alias.name.startswith('app.plugins.') for alias in node.names), path
