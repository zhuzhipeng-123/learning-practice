"""Module settings change next-start intent, never the live dispatch set."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.idempotency import IdempotencyConflictError
from app.core.module_settings import module_state, save_module_state
from app.core.ownership import register_plugin_ownership
from app.core.plugin_manifest import PluginManifest
from app.core.plugin_runtime import bind_runtime, release_runtime, runtime_for
from app.main import app
from app.storage.database import connect_database, initialize_database
from tests.helpers import disable
from tests.learning_fixtures import seed_question


def test_module_settings_read_only_state_and_restart_contract():
    with TestClient(app) as client:
        response = client.get('/api/modules')
        assert response.status_code == 200
        state = response.json()
        assert response.headers['cache-control'] == 'no-store'
        source = next(item for item in state['modules'] if item['id'] == 'sources')
        headers = {'X-Requested-With': 'learning-practice', 'Idempotency-Key': 'sources-off'}
        body = {'desired_enabled': False, 'expected_revision': source['revision']}
        result = client.post('/api/modules/sources', headers=headers, json=body)
        assert result.status_code == 200
        assert result.json()['desired_enabled'] is False
        assert result.json()['effective_enabled'] is True
        assert result.json()['restart_required'] is True
        assert client.get('/sources').status_code == 200
        assert client.get('/api/modules').json()['modules']


def test_missing_module_page_is_explicit_and_keeps_settings_reachable(tmp_path):
    root = tmp_path / 'app-data'
    root.mkdir()
    with closing(connect_database(root / 'learning.db')) as connection:
        initialize_database(connection)
        disable(connection, 'sources')
    with TestClient(app) as client:
        response = client.get('/sources')
        assert response.status_code == 404
        assert '模块当前不可用' in response.text and 'href="/settings"' in response.text
        assert client.get('/settings').status_code == 200


def test_state_reads_do_not_retire_expired_tasks_or_change_any_rows(monkeypatch):
    from app.learning.learning_clock import local_today
    from app.learning.task_allocation import add_tasks, ensure_daily_plan
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources', list)
    with TestClient(app) as client, closing(connect_database(app.state.database_path)) as saved:
        question = seed_question(saved, 'code')
        plan = ensure_daily_plan(saved, local_today() - timedelta(days=2), 'expired-plan')
        task = add_tasks(saved, plan['plan_id'], [question], 'daily', 'expired-task')['created_task_ids'][0]
        before = list(saved.iterdump())
        for _ in range(3):
            assert client.get('/api/modules').status_code == 200
            assert client.get('/settings').status_code == 200
        assert list(saved.iterdump()) == before
        assert saved.execute('SELECT status FROM task WHERE id=?', (task,)).fetchone()[0] == 'pending'


def test_saved_receipt_replays_before_later_revision_check():
    with TestClient(app) as client:
        source = next(item for item in client.get('/api/modules').json()['modules'] if item['id'] == 'sources')
        path = '/api/modules/sources'
        headers = {'X-Requested-With': 'learning-practice', 'Idempotency-Key': 'first-toggle'}
        body = {'desired_enabled': False, 'expected_revision': source['revision']}
        first = client.post(path, headers=headers, json=body)
        assert first.status_code == 200
        later = client.post(path, headers={**headers, 'Idempotency-Key': 'later-toggle'},
                            json={'desired_enabled': True, 'expected_revision': first.json()['revision']})
        assert later.status_code == 200
        replay = client.post(path, headers=headers, json=body)
        assert replay.json() == first.json()
        changed = client.post(path, headers=headers, json={**body, 'desired_enabled': True})
        assert changed.status_code == 409
        stale = client.post(path, headers={**headers, 'Idempotency-Key': 'stale-toggle'}, json=body)
        assert stale.status_code == 409
        current = next(item for item in client.get('/api/modules').json()['modules'] if item['id'] == 'sources')
        assert current['desired_enabled'] is True and current['revision'] == later.json()['revision']


def test_normal_restart_applies_saved_choice_without_deleting_data():
    with TestClient(app) as client:
        state = client.get('/api/modules').json()
        source = next(item for item in state['modules'] if item['id'] == 'sources')
        response = client.post('/api/modules/sources', headers={'X-Requested-With': 'learning-practice',
                               'Idempotency-Key': 'restart-choice'},
                               json={'desired_enabled': False, 'expected_revision': source['revision']})
        assert response.status_code == 200 and client.get('/sources').status_code == 200
        with closing(connect_database(app.state.database_path)) as saved:
            before = [tuple(row) for row in saved.execute('SELECT * FROM source ORDER BY id')]
    with TestClient(app) as client:
        assert client.get('/sources').status_code == 404
        source = next(item for item in client.get('/api/modules').json()['modules'] if item['id'] == 'sources')
        assert source['effective_enabled'] is False and source['desired_enabled'] is False
        assert source['restart_required'] is False
        with closing(connect_database(app.state.database_path)) as saved:
            assert [tuple(row) for row in saved.execute('SELECT * FROM source ORDER BY id')] == before


def test_preview_only_recomputes_changes_to_saved_choices(database, monkeypatch):
    from app.core import module_settings

    preview = module_settings.preview_availability
    choices = []

    def capture(registry, desired):
        choices.append(desired.copy())
        return preview(registry, desired)

    monkeypatch.setattr(module_settings, 'preview_availability', capture)
    modules = module_state(database)['modules']
    saved = {item['id']: item['desired_enabled'] for item in modules}
    assert choices[0] == saved
    assert len(choices) == len(saved) + 1
    for key, enabled in saved.items():
        assert {**saved, key: not enabled} in choices[1:]
    for item in modules:
        assert item['impact']['on' if item['desired_enabled'] else 'off'] == []


def test_dependency_preview_and_save_never_import_plugins(database, tmp_path, monkeypatch):
    registry = runtime_for(database)
    directory = tmp_path / 'dependent'
    directory.mkdir()
    (directory / 'plugin.py').write_text("raise AssertionError('must never import for a preview')")
    manifest = PluginManifest('dependent', '0.1.0', 'app.plugins.dependent.plugin:build_plugin',
                              ('dependent.public',), ('sources.public',), (), (), (), (), (), directory)
    register_plugin_ownership(database, manifest)
    release_runtime(database)
    bind_runtime(database, replace(registry, manifests={**registry.manifests, 'dependent': manifest}))
    def forbidden(*args, **kwargs):
        raise AssertionError('state reads and saves must not import code')
    monkeypatch.setattr('importlib.import_module', forbidden)
    before = module_state(database)
    source = next(item for item in before['modules'] if item['id'] == 'sources')
    assert source['impact']['off'] == [{'id': 'dependent', 'label': 'dependent'}]
    assert {item['id'] for item in next(item for item in before['modules'] if item['id'] == 'assessment')['optional_dependents']} == {'free_practice','knowledge_interview'}
    save_module_state(database, 'sources', False, source['revision'], 'preview-off')
    after = module_state(database)
    dependent = next(item for item in after['modules'] if item['id'] == 'dependent')
    assert dependent['status'] == 'dependency_blocked' and dependent['next_enabled'] is False
    assert 'sources' in runtime_for(database).effective


@pytest.mark.parametrize('same_key', [False, True])
def test_concurrent_module_saves_are_transactional(database, same_key):
    source = next(item for item in module_state(database)['modules'] if item['id'] == 'sources')
    location = Path(database.execute('PRAGMA database_list').fetchone()[2])
    def save(index):
        with closing(connect_database(location)) as connection:
            try:
                return save_module_state(connection, 'sources', False, source['revision'],
                                         'same-key' if same_key else f'competing-{index}')
            except IdempotencyConflictError:
                return 'conflict'
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(save, range(2)))
    if same_key:
        assert results[0] == results[1]
    else:
        assert results.count('conflict') == 1
    current = next(item for item in module_state(database)['modules'] if item['id'] == 'sources')
    assert current['desired_enabled'] is False and current['revision'] == source['revision'] + 1


def test_missing_saved_code_is_listed_and_keeps_ownership(database, tmp_path):
    manifest = PluginManifest('missing_saved', '0.1.0', 'app.plugins.missing_saved.plugin:build_plugin',
                              (), (), (), (), (), (), (), tmp_path / 'missing_saved')
    register_plugin_ownership(database, manifest)
    state = next(item for item in module_state(database)['modules'] if item['id'] == manifest.id)
    assert state['code_present'] is False and state['status'] == 'missing_code'
    assert state['desired_enabled'] is True and state['effective_enabled'] is False
    original = database.execute('SELECT manifest_snapshot_json FROM plugin_registry WHERE plugin_id=?', (manifest.id,)).fetchone()[0]
    save_module_state(database, manifest.id, False, state['revision'], 'missing-off')
    assert database.execute('SELECT manifest_snapshot_json FROM plugin_registry WHERE plugin_id=?', (manifest.id,)).fetchone()[0] == original


@pytest.mark.parametrize('plugin_id,body,status', [
    ('core', {'desired_enabled': False, 'expected_revision': 1}, 409),
    ('learning', {'desired_enabled': False, 'expected_revision': 1}, 409),
    ('sources', {'desired_enabled': 'false', 'expected_revision': 1}, 422),
    ('sources', {'desired_enabled': False, 'expected_revision': True}, 422),
    ('unknown', {'desired_enabled': True, 'expected_revision': 1}, 409),
])
def test_invalid_module_controls_cannot_change_resident_protections(plugin_id, body, status):
    with TestClient(app) as client:
        response = client.post('/api/modules/' + plugin_id,
                               headers={'X-Requested-With': 'learning-practice', 'Idempotency-Key': 'invalid-toggle'}, json=body)
        assert response.status_code == status
        with closing(connect_database(app.state.database_path)) as saved:
            assert saved.execute("SELECT SUM(desired_enabled) FROM plugin_registry WHERE plugin_id IN ('core','learning')").fetchone()[0] == 2
            assert saved.execute("SELECT COUNT(*) FROM idempotency_record WHERE operation='module_state'").fetchone()[0] == 0


def test_startup_pauses_missing_workflows_and_preserves_frozen_requests(tmp_path, monkeypatch):
    import json
    from datetime import UTC, datetime

    from app.core.llm_config import freeze_request
    from app.core.model_jobs import create_job
    from app.learning.learning_clock import local_today
    from app.learning.task_allocation import ensure_daily_plan
    root = tmp_path / 'app-data'
    root.mkdir()
    with closing(connect_database(root / 'learning.db')) as saved:
        initialize_database(saved)
        seed_question(saved, 'code')
        source = saved.execute('SELECT id FROM source').fetchone()[0]
        plan = ensure_daily_plan(saved, local_today(), 'retained-plan')
        now = datetime.now(UTC).isoformat()
        summary = json.dumps({'frozen': 'alignment evidence'})
        saved.execute("INSERT INTO alignment_run VALUES ('retained-alignment',?,?,NULL,'running',?,'retained alignment error')",
                      (source, now, summary))
        saved.execute("INSERT INTO free_practice_batch VALUES ('retained-batch','retained-request','code','{}',?,'queued',NULL,'retained batch error',?,?)",
                      (plan['plan_id'], now, now))
        saved.execute("INSERT INTO sync_run(id,source_id,started_at,status,error) VALUES ('retained-read',?,?,'running','retained read error')", (source, now))
        create_job(saved, 'retained-model', 'retained-model', 'interview_followup', now)
        freeze_request(saved, 'retained-model', 'interview_followup', {'session_id': 'synthetic-frozen-session'})
        saved.execute("UPDATE model_job SET status='running',error='retained provider error' WHERE id='retained-model'")
        saved.execute("UPDATE model_request SET response_text='retained reply',response_model='synthetic' WHERE job_id='retained-model'")
        frozen_request = tuple(saved.execute("SELECT * FROM model_request WHERE job_id='retained-model'").fetchone())
        for plugin_id in ('sources','free_practice','knowledge_interview'):
            disable(saved, plugin_id)
    calls = []
    def forbidden(*args, **kwargs):
        calls.append(True)
        raise AssertionError('startup and state reads must not dispatch work')
    monkeypatch.setattr('app.core.model_execution.client_for_config', forbidden)
    monkeypatch.setattr('app.adapters.lark_cli.LarkCliClient.run_read', forbidden)
    for lifetime in range(2):
        with TestClient(app) as client, closing(connect_database(root / 'learning.db')) as saved:
            assert tuple(saved.execute("SELECT * FROM model_request WHERE job_id='retained-model'").fetchone()) == frozen_request
            alignment = saved.execute("SELECT * FROM alignment_run WHERE id='retained-alignment'").fetchone()
            assert alignment['status'] == 'recoverable' and alignment['summary_json'] == summary
            assert 'retained alignment error' in alignment['error']
            batch = saved.execute("SELECT * FROM free_practice_batch WHERE id='retained-batch'").fetchone()
            assert batch['status'] == 'interrupted' and batch['payload_json'] == '{}'
            assert 'retained batch error' in batch['error']
            model = saved.execute("SELECT * FROM model_job WHERE id='retained-model'").fetchone()
            assert model['status'] == 'failed' and 'retained provider error' in model['error']
            assert 'retained read error' in saved.execute("SELECT error FROM sync_run WHERE id='retained-read'").fetchone()[0]
            state = client.get('/api/modules').json()
            assert {item['id']: item['jobs']['paused'] for item in state['modules']
                    if item['id'] in {'sources','free_practice','knowledge_interview'}} == {
                        'sources': 1, 'free_practice': 1, 'knowledge_interview': 1}
            if lifetime == 0:
                for item in state['modules']:
                    if item['id'] in {'sources','free_practice','knowledge_interview'}:
                        result = client.post('/api/modules/' + item['id'],
                            headers={'X-Requested-With': 'learning-practice', 'Idempotency-Key': 'reenable-' + item['id']},
                            json={'desired_enabled': True, 'expected_revision': item['revision']})
                        assert result.status_code == 200
                assert client.get('/sources').status_code == 404
    assert calls == []
