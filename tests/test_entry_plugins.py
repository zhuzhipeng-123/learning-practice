"""Optional page workflows leave resident learning records usable."""

import os
import subprocess
import sys
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.core.ownership import register_plugin_ownership
from app.core.plugin_manifest import PluginManifest
from app.core.plugin_runtime import bind_runtime, release_runtime, runtime_for
from app.learning.learning_clock import local_today
from app.main import app
from app.plugins.today.tasks import create_daily_plan
from app.storage.database import connect_database, initialize_database
from tests.test_practice_review import seed_question


def disable(connection, plugin_id):
    if not connection.execute('SELECT 1 FROM plugin_registry WHERE plugin_id=?', (plugin_id,)).fetchone():
        register_plugin_ownership(connection, PluginManifest(
            plugin_id, '0.1.0', f'app.plugins.{plugin_id}.plugin:build_plugin',
            (), (), (), (), (), (), (), Path('app/plugins', plugin_id).resolve()))
    connection.execute('UPDATE plugin_registry SET desired_enabled=0 WHERE plugin_id=?', (plugin_id,))
    connection.commit()


@pytest.mark.parametrize('plugin_id,page,endpoint', [
    ('today', '/', '/api/practice/current'),
    ('free_practice', '/free-practice', '/api/free-practice/state'),
    ('review', '/review', '/api/questions/missing/start-review'),
])
def test_entry_can_disable_without_losing_existing_practice(tmp_path, monkeypatch, plugin_id, page, endpoint):
    root = tmp_path / 'app-data'
    root.mkdir()
    monkeypatch.setattr('app.learning.practice.local_today', local_today)
    with closing(connect_database(root / 'learning.db')) as saved:
        initialize_database(saved)
        seed_question(saved, 'code')
        task_id = create_daily_plan(saved, local_today(), 1, 0, {}, 'before-disable')['tasks'][0]['id']
        disable(saved, plugin_id)
    with TestClient(app) as client:
        headers = {'X-Requested-With': 'learning-practice', 'Idempotency-Key': 'after-disable'}
        response = client.post(endpoint, headers=headers) if plugin_id == 'review' else client.get(endpoint)
        assert response.status_code == 404
        unavailable = client.get(page)
        if plugin_id == 'today':
            assert unavailable.status_code == 200
            assert '可用模块' in unavailable.text and 'plugins/today/today.js' not in unavailable.text
        else:
            assert unavailable.status_code == 404
        assert client.get('/practice/' + task_id).status_code == 200
        now = datetime.now(UTC).isoformat()
        assert client.post(f'/api/tasks/{task_id}/attempts', headers=headers,
                           json={'entry_mode': 'daily', 'started_at': now}).status_code == 200
        result = client.post(f'/api/tasks/{task_id}/code-submit', headers=headers,
                             json={'entry_mode': 'daily', 'submitted_at': now,
                                   'code_self_result': 'cannot_solve', 'mastery_level': 'unknown'})
        assert result.status_code == 200, result.text
        with closing(connect_database(root / 'learning.db')) as saved:
            assert saved.execute('SELECT COUNT(*) FROM attempt WHERE submitted_at IS NOT NULL').fetchone()[0] == 1
            assert saved.execute("SELECT COUNT(*) FROM review_round WHERE status='active'").fetchone()[0] == 1
        if plugin_id != 'today':
            assert f'href="{page}"' not in client.get('/').text


def test_clean_host_does_not_import_disabled_entry_plugins(tmp_path):
    root = tmp_path / 'core-only'
    root.mkdir()
    with closing(connect_database(root / 'learning.db')) as saved:
        initialize_database(saved)
        for plugin_id in ('today', 'free_practice', 'review'):
            disable(saved, plugin_id)
    script = '''
import builtins, importlib
original, dynamic = builtins.__import__, importlib.import_module
def guarded(name, *args, **kwargs):
    assert not name.startswith(('app.plugins.today', 'app.plugins.free_practice', 'app.plugins.review')), name
    return original(name, *args, **kwargs)
def guarded_dynamic(name, *args, **kwargs):
    assert not name.startswith(('app.plugins.today', 'app.plugins.free_practice', 'app.plugins.review')), name
    return dynamic(name, *args, **kwargs)
builtins.__import__, importlib.import_module = guarded, guarded_dynamic
from fastapi.testclient import TestClient
from app.main import app
with TestClient(app) as client:
    assert '可用模块' in client.get('/').text
    assert client.get('/settings').status_code == 200
    assert client.get('/sources').status_code == 200
    assert client.get('/api/free-practice/state').status_code == 404
'''
    result = subprocess.run([sys.executable, '-c', script], capture_output=True, text=True, timeout=30,
                            env={**os.environ, 'LEARNING_DATA_DIR': str(root), 'AGNES_API_KEY': '',
                                 'LEARNING_SOURCE_CONFIG': str(root / 'missing.json')}, check=False)
    assert result.returncode == 0, result.stdout + result.stderr


def test_queued_free_batch_cannot_start_in_a_new_runtime(database, monkeypatch):
    from app.plugins.free_practice import free_batches
    from tests.test_free_batches import spec

    seed_question(database, 'code')
    scheduled = []
    monkeypatch.setattr(free_batches._pool, 'submit', lambda function, *args: scheduled.append((function, args)))
    batch = free_batches.queue_batch(database, spec('code'), 'queued-owner')
    registry = runtime_for(database)
    release_runtime(database)
    bind_runtime(database, registry)
    function, args = scheduled[0]
    function(*args)
    assert database.execute('SELECT status FROM free_practice_batch WHERE id=?', (batch['id'],)).fetchone()[0] == 'queued'
    assert database.execute('SELECT COUNT(*) FROM task').fetchone()[0] == 0


def test_complete_application_lifetimes_do_not_accumulate_router_lifespan_wrappers():
    original = app.router.lifespan_context
    for _ in range(3):
        with TestClient(app) as client:
            assert client.get('/health').status_code == 200
        assert app.router.lifespan_context is original


def test_direct_free_request_keeps_one_owner_across_selection_and_allocation(monkeypatch):
    import json

    from app.plugins.free_practice import api
    from tests.test_student_workflow import pool

    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources', list)

    def selected(messages, **kwargs):
        context = json.loads(messages[1]['content'])
        return SimpleNamespace(content=json.dumps({'question_ids': [item['id'] for item in context['questions']]}),
                               model='synthetic')

    monkeypatch.setattr('app.core.model_execution.client_for_config', lambda _: SimpleNamespace(complete=selected))
    original = api.select_by_description

    def restarted(connection, *args, **kwargs):
        result = original(connection, *args, **kwargs)
        registry = runtime_for(connection)
        release_runtime(connection)
        bind_runtime(connection, registry)
        return result

    monkeypatch.setattr(api, 'select_by_description', restarted)
    with TestClient(app) as client, closing(connect_database(app.state.database_path)) as saved:
        pool(saved, 3, 'code')
        saved.commit()
        headers = {'X-Requested-With': 'learning-practice', 'Idempotency-Key': 'direct-owner'}
        body = {'question_source': 'original', 'question_type': 'code', 'mode': 'topic',
                'theme': 'Synthetic practice', 'count': 1}
        rejected = client.post('/api/free-practice', headers=headers, json=body)
        assert rejected.status_code == 409
        assert saved.execute('SELECT COUNT(*) FROM task').fetchone()[0] == 0
        assert saved.execute('SELECT COUNT(*) FROM daily_plan').fetchone()[0] == 0
        monkeypatch.setattr(api, 'select_by_description', original)
        resumed = client.post('/api/free-practice', headers=headers, json=body)
        assert resumed.status_code == 200 and resumed.json()['added'] == 1
        assert saved.execute('SELECT COUNT(*) FROM task').fetchone()[0] == 1
