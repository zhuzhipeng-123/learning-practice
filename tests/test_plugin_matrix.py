"""Real source removal, resident boundaries, and additions without sibling edits."""
import ast
import json
import os
import shutil
import subprocess
import sys
from importlib.util import resolve_name
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PLUGINS = tuple(sorted(path.parent.name for path in (ROOT/'app/plugins').glob('*/plugin.json')))


def check_imports(path, source):
    parts = path.parts
    owner = parts[2] if parts[1] == 'plugins' and len(parts) > 3 else None
    package = '.'.join(parts[:-1])
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom):
            module = resolve_name('.' * node.level + (node.module or ''), package) if node.level else node.module or ''
            names = [module, *(module + '.' + alias.name for alias in node.names)]
        else:
            names = [item.name for item in node.names] if isinstance(node, ast.Import) else []
        for name in names:
            if name.startswith('app.plugins.'):
                assert name.split('.')[2] == owner, (path, node.lineno, name)
            if owner:
                assert not name.startswith('app.services'), (path, node.lineno, name)


def test_business_imports_stay_within_declared_layers():
    for path in (ROOT / 'app').rglob('*.py'):
        check_imports(path.relative_to(ROOT), path.read_text(encoding='utf-8'))


@pytest.mark.parametrize('source', ['import app.plugins.other', 'from app.plugins.other import internals',
                                  'from app.plugins import other', 'from ..other import internals',
                                  'from app import services', 'from app.services import old'])
def test_boundary_guard_rejects_absolute_and_relative_sibling_imports(source):
    with pytest.raises(AssertionError):
        check_imports(Path('app/plugins/sample/plugin.py'), source)


def test_added_sample_model_runs_via_shared_executor_without_sibling_changes(database, tmp_path, monkeypatch):
    import importlib
    import json
    from types import SimpleNamespace

    from fastapi.templating import Jinja2Templates

    import app.plugins
    from app.core.llm_config import configured_modules, get_module_settings_view, save_module_config
    from app.core.model_execution import run_module_job
    from app.core.plugin_runtime import application_registry, bind_runtime, release_runtime
    from app.learning.api import LearningAPI

    root = tmp_path / 'plugins'
    shutil.copytree(ROOT / 'tests/fixtures/plugins', root)
    monkeypatch.setattr(app.plugins, '__path__', [str(root), str(ROOT / 'app/plugins')])
    monkeypatch.delitem(sys.modules, 'app.plugins.sample.plugin', raising=False)
    monkeypatch.delitem(sys.modules, 'app.plugins.sample', raising=False)
    importlib.invalidate_caches()
    release_runtime(database)
    registry = application_registry(database, root, {'core.templates': Jinja2Templates(directory=root),
                                                    'core.model': run_module_job, 'learning.public': LearningAPI()})
    bind_runtime(database, registry)
    settings = get_module_settings_view(database, 'sample_question')
    assert settings['label'] == 'Sample question'
    assert 'sample_question' in configured_modules(database)
    calls = []
    def complete(messages, **kwargs):
        calls.append(messages)
        return SimpleNamespace(content=json.dumps({'answer': 'fake: How?'}), model='local-fake')
    result = run_module_job(database, 'sample_question', 'sample-target', 'same-key',
                            client=SimpleNamespace(complete=complete))
    saved = database.execute('SELECT config_json FROM model_request WHERE job_id=?', (result['job_id'],)).fetchone()[0]
    save_module_config(database, 'sample_question', 'second-fake', 'New private prompt', 2048)
    replay = run_module_job(database, 'sample_question', 'sample-target', 'same-key',
                            client=SimpleNamespace(complete=complete))
    assert result == replay and len(calls) == 1
    assert database.execute('SELECT config_json FROM model_request WHERE job_id=?', (result['job_id'],)).fetchone()[0] == saved
    assert get_module_settings_view(database, 'sample_question')['prompt'] == 'New private prompt'
    assert result['result_id'] == 'fake: How?'
    assert database.execute('SELECT owner_plugin_id FROM model_job WHERE id=?', (result['job_id'],)).fetchone()[0] == 'sample'
    from fastapi.testclient import TestClient

    from app.main import app
    monkeypatch.setattr('app.main.PLUGIN_ROOT', root)
    with TestClient(app) as client:
        assert 'Sample question' in client.get('/settings').text
        assert client.get('/sample').status_code == 200
        assert client.get('/static/plugins/sample/sample.js').status_code == 200
        modules = client.get('/api/model-settings').json()['modules']
        assert next(item for item in modules if item['module']=='sample_question')['contract'] == settings['contract']
        saved = client.post('/api/model-settings/sample_question', headers={'X-Requested-With':'learning-practice'},
                            json={'model':'local-fake','prompt':'HTTP edited sample prompt','max_tokens':1024})
        assert saved.status_code == 200 and saved.json()['prompt']=='HTTP edited sample prompt'


@pytest.mark.parametrize('removed', [(item,) for item in PLUGINS] + [PLUGINS])
def test_application_survives_actual_plugin_directory_removal(tmp_path, removed):
    copy = tmp_path / 'source-copy'
    copy.mkdir()
    for name in ('app', 'scripts'):
        shutil.copytree(ROOT / name, copy / name, ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
    shutil.copyfile(ROOT / 'pyproject.toml', copy / 'pyproject.toml')
    if removed != PLUGINS:
        dependent = copy / 'app/plugins/dependent'
        dependent.mkdir()
        (dependent / '__init__.py').write_text('', encoding='utf-8')
        (dependent / 'plugin.json').write_text(json.dumps({
            'id':'dependent','version':'0.1.0','contract_version':1,
            'entrypoint':'app.plugins.dependent.plugin:build_plugin','provides':['dependent.public'],
            'requires':['sources.public'],'optional':[],'owns_tables':[],'asset_prefixes':[],
            'model_purposes':[],'navigation':[{'path':'/dependent','label':'Dependent test','order':99}]}),encoding='utf-8')
        (dependent / 'plugin.py').write_text(
            "from fastapi import APIRouter\nfrom app.core.plugin_api import PluginSpec\n"
            "def build_plugin(context):\n    provider=context.capability('sources.public')\n"
            "    router=APIRouter()\n    @router.get('/dependent')\n"
            "    def read():\n        return {'reader':callable(provider.read_status)}\n"
            "    return PluginSpec(routers=(router,),capabilities={'dependent.public':provider})\n",encoding='utf-8')
    assert not (copy / '.env').exists() and not (copy / 'data').exists()
    # Removing only current temporary copies is the actual missing-code rehearsal.
    for plugin_id in removed:
        target = (copy / 'app/plugins' / plugin_id).resolve()
        assert target.is_relative_to(copy.resolve()) and not target.is_symlink() and not target.is_junction()
        shutil.rmtree(target)
    script = ROOT / 'tests/fixtures/plugin_removal_probe.py'
    result = subprocess.run([sys.executable, '-W', 'error', str(script), str(copy), *removed], cwd=copy,
                            capture_output=True, text=True, timeout=60,
                            env={**os.environ, 'PYTHONPATH': str(copy), 'AGNES_API_KEY': '',
                                 'PYTHONIOENCODING': 'utf-8',
                                 'LEARNING_DATA_DIR': str(tmp_path / 'isolated-data'),
                                 'LEARNING_SOURCE_CONFIG': str(tmp_path / 'missing.json')}, check=False)
    assert result.returncode == 0, result.stdout + result.stderr
