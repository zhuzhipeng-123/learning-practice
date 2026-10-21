"""Removable model workflows keep resident learning evidence accessible."""
import json
import os
import subprocess
import sys
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.storage.database import connect_database, initialize_database
from tests.test_entry_plugins import disable
from tests.test_practice_review import seed_question


@pytest.mark.parametrize('plugin_id,path', [
    ('knowledge_interview', '/interview'),
    ('assessment', '/api/model-jobs/missing/run'),
    ('reflection', '/api/reflections/user'),
])
def test_model_workflow_can_disable(tmp_path, plugin_id, path):
    root = tmp_path / 'app-data'
    root.mkdir()
    with closing(connect_database(root / 'learning.db')) as saved:
        initialize_database(saved)
        disable(saved, plugin_id)
    with TestClient(app) as client:
        response = (client.get(path) if path == '/interview' else
                    client.post(path, headers={'X-Requested-With': 'learning-practice'}))
        assert response.status_code == 404
        assert client.get('/settings').status_code == 200
        if plugin_id == 'reflection':
            assert 'id="daily-reflection"' not in client.get('/').text


def test_unknown_purpose_is_rejected_before_job_creation(database):
    from app.core.plugin_runtime import execute_model
    with pytest.raises(Exception, match='模块|purpose'):
        execute_model(database, 'unknown_purpose', 'target', 'key')
    assert database.execute('SELECT COUNT(*) FROM model_job').fetchone()[0] == 0


def test_disabled_assessment_keeps_theory_submission_and_manual_adoption(tmp_path, monkeypatch):
    from app.learning.learning_clock import local_today
    from app.plugins.today.tasks import create_daily_plan
    monkeypatch.setattr('app.learning.practice.local_today', local_today)
    root = tmp_path / 'app-data'
    root.mkdir()
    with closing(connect_database(root / 'learning.db')) as saved:
        initialize_database(saved)
        seed_question(saved, 'theory')
        task = create_daily_plan(saved, local_today(), 0, 1, {}, 'before-off')['tasks'][0]['id']
        disable(saved, 'assessment')
    headers = {'X-Requested-With': 'learning-practice', 'Idempotency-Key': 'saved-without-model'}
    with TestClient(app) as client:
        assert client.post(f'/api/tasks/{task}/attempts', headers=headers,
                           json={'entry_mode': 'daily', 'started_at': datetime.now(UTC).isoformat()}).status_code == 200
        response = client.post(f'/api/tasks/{task}/theory-submit', headers=headers,
                               json={'entry_mode': 'daily', 'answer_text': 'Synthetic independent answer',
                                     'submitted_at': datetime.now(UTC).isoformat()})
        assert response.status_code == 200, response.text
        result = response.json()
        page = client.get('/practice/' + task)
        assert 'id="run-evaluation"' not in page.text and 'id="correct-evaluation"' in page.text
        assert client.post(f"/api/model-jobs/{result['job_id']}/run", headers=headers).status_code == 404
        adopted = client.post(f"/api/attempts/{result['attempt_id']}/evaluation",
                              headers={**headers, 'Idempotency-Key': 'manual-after-off'},
                              json={'verdict': 'needs_review', 'expected_adoption': None})
        assert adopted.status_code == 200, adopted.text
    with closing(connect_database(root / 'learning.db')) as saved:
        job = saved.execute('SELECT * FROM model_job').fetchone()
        assert job['owner_plugin_id'] == 'assessment' and job['status'] == 'pending'
        assert saved.execute('SELECT COUNT(*) FROM model_request').fetchone()[0] == 0
        assert saved.execute('SELECT COUNT(*) FROM evaluation WHERE adopted=1').fetchone()[0] == 1


def test_disabled_interview_keeps_protected_saved_evidence(tmp_path):
    from app.learning.interview import add_turn, start_session
    from app.learning.learning_clock import local_today
    from app.plugins.today.tasks import create_daily_plan
    root = tmp_path / 'app-data'
    root.mkdir()
    with closing(connect_database(root / 'learning.db')) as saved:
        initialize_database(saved)
        question = seed_question(saved, 'theory')
        task = create_daily_plan(saved, local_today(), 0, 1, {}, 'saved-session')['tasks'][0]['id']
        session = start_session(saved, task, datetime.now(UTC))
        add_turn(saved, session, 'user', 'Synthetic saved interview answer', datetime.now(UTC))
        disable(saved, 'knowledge_interview')
    headers = {'X-Requested-With': 'learning-practice'}
    with TestClient(app) as client:
        page = client.get('/interview/' + session)
        assert page.status_code == 200
        assert 'id="interview-answer"' not in page.text
        assert 'interview_saved.js' in page.text and 'plugins/knowledge_interview/interview.js' not in page.text
        assert 'theory reference' not in page.text and 'Synthetic saved interview answer' not in page.text
        assert client.post(f'/api/interviews/{session}/turns', headers=headers, json={}).status_code == 404
        assert client.get(f'/api/interviews/{session}/conversation').status_code == 404
        with closing(connect_database(root / 'learning.db')) as saved:
            assert saved.execute('SELECT COUNT(*) FROM question_exposure').fetchone()[0] == 0
        dialogue = client.post(f'/api/interviews/{session}/dialogue', headers=headers)
        assert dialogue.status_code == 200 and dialogue.json()['turns'][0]['content'] == 'Synthetic saved interview answer'
        reference = client.post(f'/api/interviews/{session}/reference', headers=headers, json={})
        assert reference.status_code == 200 and reference.json()['reference_text'] == 'theory reference'
    with closing(connect_database(root / 'learning.db')) as saved:
        assert saved.execute('SELECT 1 FROM question_exposure WHERE question_id=?', (question,)).fetchone()
        assert saved.execute('SELECT COUNT(*) FROM interview_turn').fetchone()[0] == 1


def test_reflection_is_available_without_today(tmp_path):
    root = tmp_path / 'app-data'
    root.mkdir()
    with closing(connect_database(root / 'learning.db')) as saved:
        initialize_database(saved)
        disable(saved, 'today')
    with TestClient(app) as client:
        page = client.get('/reflections')
        assert page.status_code == 200 and 'id="daily-reflection"' in page.text
        response = client.post('/api/reflections/user', headers={'X-Requested-With': 'learning-practice',
                               'Idempotency-Key': 'independent-reflection'},
                               json={'activity_date': '2026-10-19', 'content': 'Synthetic reflection',
                                     'created_at': datetime.now(UTC).isoformat()})
        assert response.status_code == 200


def test_disabled_model_plugins_are_not_imported_in_a_fresh_host(tmp_path):
    root = tmp_path / 'no-model-workflows'
    root.mkdir()
    with closing(connect_database(root / 'learning.db')) as saved:
        initialize_database(saved)
        for plugin_id in ('assessment', 'knowledge_interview', 'reflection'):
            disable(saved, plugin_id)
    script = '''
import builtins, importlib
original, dynamic = builtins.__import__, importlib.import_module
blocked = ('app.plugins.assessment', 'app.plugins.knowledge_interview', 'app.plugins.reflection')
def guarded(name, *args, **kwargs):
    assert not name.startswith(blocked), name
    return original(name, *args, **kwargs)
def guarded_dynamic(name, *args, **kwargs):
    assert not name.startswith(blocked), name
    return dynamic(name, *args, **kwargs)
builtins.__import__, importlib.import_module = guarded, guarded_dynamic
from fastapi.testclient import TestClient
from app.main import app
with TestClient(app) as client:
    assert client.get('/').status_code == 200
    assert client.get('/free-practice').status_code == 200
    assert client.get('/review').status_code == 200
    assert client.get('/settings').status_code == 200
    assert client.get('/interview').status_code == 404
    assert client.get('/reflections').status_code == 404
'''
    result = subprocess.run([sys.executable, '-c', script], capture_output=True, text=True, timeout=30,
                            env={**os.environ, 'LEARNING_DATA_DIR': str(root), 'AGNES_API_KEY': '',
                                 'LEARNING_SOURCE_CONFIG': str(root / 'missing.json')}, check=False)
    assert result.returncode == 0, result.stdout + result.stderr


def test_model_migration_freezes_known_owners_and_stops_unknown_jobs(tmp_path, monkeypatch):
    from app.storage.migrations import migrate
    with closing(connect_database(tmp_path / 'old.db')) as saved:
        with monkeypatch.context() as old:
            old.setattr('app.storage.migrations.CURRENT_VERSION', 21)
            initialize_database(saved)
        columns = 'id,business_key,purpose,status,retry_count,created_at,updated_at'
        for purpose in ('theory_evaluation', 'interview_followup', 'daily_reflection', 'practice_selection', 'source_parsing', 'unknown_old'):
            saved.execute(f"INSERT INTO model_job({columns}) VALUES (?,?,?,'pending',0,'old','old')", (purpose, purpose, purpose))
        saved.commit()
        migrate(saved)
        rows = {row['purpose']: dict(row) for row in saved.execute('SELECT * FROM model_job')}
        assert [rows[p]['owner_plugin_id'] for p in rows] == ['assessment', 'knowledge_interview', 'reflection',
                                                            'free_practice', 'sources', None]
        assert rows['unknown_old']['status'] == 'failed' and '未知模型purpose' in rows['unknown_old']['error']
        assert all(rows[p]['created_at'] == 'old' for p in rows)


def test_late_model_failure_does_not_write_new_runtime_state(database):
    from app.core.model_execution import run_module_job
    from app.core.plugin_runtime import (
        PluginUnavailable,
        bind_runtime,
        release_runtime,
        runtime_for,
    )
    registry = runtime_for(database)
    def complete(*args, **kwargs):
        release_runtime(database)
        bind_runtime(database, registry)
        return SimpleNamespace(content=json.dumps({'question_ids': []}), model='old-synthetic')
    with pytest.raises(PluginUnavailable):
        run_module_job(database, 'practice_selection', 'selection', 'before-restart',
                       SimpleNamespace(complete=complete), {'source_id': 'selection', 'questions': []})
    job = database.execute('SELECT * FROM model_job').fetchone()
    assert job['owner_plugin_id'] == 'free_practice' and job['status'] == 'running'
    assert job['retry_count'] == 0 and job['error'] is None
    assert database.execute('SELECT response_text FROM model_request').fetchone()[0] is None


def test_job_with_wrong_owner_never_dispatches(database):
    from app.core.model_jobs import ModelJobError, _claim_job, create_job
    create_job(database, 'wrong-owner', 'wrong-owner', 'practice_selection', datetime.now(UTC).isoformat())
    database.execute("UPDATE model_job SET owner_plugin_id='sources'")
    database.commit()
    with pytest.raises(ModelJobError, match='归属'):
        _claim_job(database, 'wrong-owner')
    assert database.execute('SELECT COUNT(*) FROM model_job_execution').fetchone()[0] == 0


def test_missing_optional_assessment_blocks_generation_before_call(database):
    from app.core.model_execution import run_module_job
    from app.core.plugin_runtime import (
        PluginUnavailable,
        application_registry,
        bind_runtime,
        release_runtime,
        runtime_for,
    )
    registry = runtime_for(database)
    disable(database, 'assessment')
    release_runtime(database)
    plugin_root = Path(__file__).resolve().parents[1] / 'app' / 'plugins'
    bind_runtime(database, application_registry(database, plugin_root,
                 {key: value for key, value in registry.capabilities.items() if key.startswith(('core.', 'learning.'))}))
    calls = []
    with pytest.raises(PluginUnavailable):
        run_module_job(database, 'practice_generation', 'generation', 'blocked-before-call',
                       SimpleNamespace(complete=lambda *a, **k: calls.append(a)), {'source_id': 'generation'})
    assert calls == []
    assert database.execute('SELECT COUNT(*) FROM model_job').fetchone()[0] == 0


def test_owned_model_requests_survive_backup_without_workflow_code(database, tmp_path):
    from app.core.exports import export_learning_data
    from app.core.model_jobs import create_job
    from app.core.plugin_runtime import release_runtime
    from scripts.restore_backup import restore_backup
    for plugin_id, purpose in [('assessment', 'theory_evaluation'), ('reflection', 'daily_reflection'),
                               ('knowledge_interview', 'interview_followup')]:
        create_job(database, purpose, purpose, purpose, datetime.now(UTC).isoformat())
        disable(database, plugin_id)
    before = [tuple(row) for row in database.execute('SELECT * FROM model_job ORDER BY id')]
    release_runtime(database)
    archive = export_learning_data(database, tmp_path / 'model-jobs.zip', tmp_path / 'media')
    destination = tmp_path / 'restored-jobs'
    restore_backup(archive, destination)
    with closing(connect_database(destination / 'learning.db')) as restored:
        assert [tuple(row) for row in restored.execute('SELECT * FROM model_job ORDER BY id')] == before
        assert restored.execute('SELECT SUM(desired_enabled) FROM plugin_registry WHERE plugin_id IN '
                                "('assessment','reflection','knowledge_interview')").fetchone()[0] == 0


def test_opening_cannot_publish_session_after_parent_runtime_ends(database, monkeypatch):
    from app.core import plugin_runtime
    from app.plugins.knowledge_interview.interview_setup import prepare_direction
    original = plugin_runtime.execute_model
    registry = plugin_runtime.runtime_for(database)
    def completed_then_stopped(connection, *args, **kwargs):
        result = original(connection, *args, **kwargs)
        if args[0] != 'interview_preparation':
            return result
        disable(connection, 'knowledge_interview')
        plugin_runtime.release_runtime(connection)
        core = {key: value for key, value in registry.capabilities.items() if key.startswith(('core.', 'learning.'))}
        plugin_runtime.bind_runtime(connection, plugin_runtime.application_registry(connection,
            Path(__file__).resolve().parents[1] / 'app' / 'plugins', core))
        return result
    monkeypatch.setattr(plugin_runtime, 'execute_model', completed_then_stopped)
    fake = SimpleNamespace(complete=lambda *a, **k: SimpleNamespace(model='synthetic', content=json.dumps({
        'question': '相同业务请求重试时应如何保持幂等？', 'reference_text': '使用稳定业务标识，事务保存原结果，再次请求恢复相同结果。'})))
    with pytest.raises(plugin_runtime.PluginUnavailable):
        prepare_direction(database, 'opening', '幂等与响应丢失', '', [], 'old-opening', fake)
    assert database.execute('SELECT COUNT(*) FROM question').fetchone()[0] == 0
    assert database.execute('SELECT COUNT(*) FROM interview_session').fetchone()[0] == 0
    assert database.execute("SELECT COUNT(*) FROM model_job WHERE status='complete'").fetchone()[0] == 2
    monkeypatch.setattr(plugin_runtime, 'execute_model', original)
    database.execute("UPDATE plugin_registry SET desired_enabled=1 WHERE plugin_id='knowledge_interview'")
    database.commit()
    plugin_runtime.release_runtime(database)
    core = {key: value for key, value in registry.capabilities.items() if key.startswith(('core.', 'learning.'))}
    plugin_runtime.bind_runtime(database, plugin_runtime.application_registry(database,
        Path(__file__).resolve().parents[1] / 'app' / 'plugins', core))
    never_called = SimpleNamespace(complete=lambda *a, **k: (_ for _ in ()).throw(AssertionError('frozen job must be reused')))
    recovered = prepare_direction(database, 'opening', '幂等与响应丢失', '', [], 'old-opening', never_called)
    assert recovered['session_id']
    assert prepare_direction(database, 'opening', '幂等与响应丢失', '', [], 'old-opening', never_called) == recovered
    assert database.execute('SELECT COUNT(*) FROM question').fetchone()[0] == 1
    assert database.execute('SELECT COUNT(*) FROM interview_session').fetchone()[0] == 1
    assert database.execute('SELECT COUNT(*) FROM model_job').fetchone()[0] == 2


def test_frozen_request_cannot_claim_a_new_runtime(database, monkeypatch):
    from app.core import model_execution, plugin_runtime
    original = model_execution.freeze_request
    registry = plugin_runtime.runtime_for(database)
    calls = []
    def frozen_then_rebound(connection, *args, **kwargs):
        result = original(connection, *args, **kwargs)
        plugin_runtime.release_runtime(connection)
        plugin_runtime.bind_runtime(connection, registry)
        return result
    monkeypatch.setattr(model_execution, 'freeze_request', frozen_then_rebound)
    with pytest.raises(plugin_runtime.PluginUnavailable):
        model_execution.run_module_job(database, 'practice_selection', 'selection', 'old-prepare',
            SimpleNamespace(complete=lambda *a, **k: calls.append(a)), {'source_id': 'selection', 'questions': []})
    assert calls == []
    assert database.execute('SELECT status FROM model_job').fetchone()[0] == 'pending'
    assert database.execute('SELECT COUNT(*) FROM model_job_execution').fetchone()[0] == 0
