"""The direct API and durable batches deliberately keep different contracts."""

from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from app.core.model_jobs import ModelJobError
from app.main import app
from app.plugins.free_practice.free_batches import batch_state, run_batch
from app.storage.database import connect_database
from tests.learning_fixtures import pool

HEADERS = {'X-Requested-With': 'learning-practice', 'Idempotency-Key': 'contract'}


def test_optional_direct_type_and_distinct_result_envelopes(monkeypatch):
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources', list)
    monkeypatch.setattr('app.plugins.free_practice.free_batches.schedule_batch', lambda *a, **k: None)
    with TestClient(app) as client, closing(connect_database(app.state.database_path)) as db:
        pool(db, 4, 'code')
        pool(db, 4, 'theory')
        db.commit()
        spec = {'question_source': 'original', 'mode': 'random', 'count': 1}
        invalid = client.post('/api/free-practice/batches', headers=HEADERS, json=spec)
        assert invalid.status_code == 422
        assert db.execute('SELECT COUNT(*) FROM daily_plan').fetchone()[0] == 0
        direct = client.post('/api/free-practice', headers=HEADERS, json=spec)
        assert direct.status_code == 200
        assert direct.json()['added'] == 1
        assert set(direct.json()) == {
            'requested', 'added', 'missing', 'task_ids', 'source_checked',
            'used_cache', 'tasks', 'freshness',
        }
        assert direct.json()['freshness']['used_cache'] is True
        assert len(direct.json()['tasks']) == 1
        queued = client.post('/api/free-practice/batches',
                             headers={**HEADERS, 'Idempotency-Key': 'batch-contract'},
                             json={**spec, 'question_type': 'code'})
        assert queued.status_code == 200
        run_batch(app.state.database_path, queued.json()['id'])
        saved = batch_state(db, queued.json()['id'])
        assert saved['status'] == 'complete'
        assert set(saved['result']) == set(direct.json()) - {'freshness'}
        assert len(saved['result']['tasks']) == 1


@pytest.mark.parametrize('error_type', [ValueError, ModelJobError])
def test_direct_selection_failure_precedes_plan_creation(monkeypatch, error_type):
    def fail(*args, **kwargs):
        raise error_type('Synthetic selection failure')

    monkeypatch.setattr('app.plugins.free_practice.free_requests.select_by_description', fail)
    with TestClient(app) as client, closing(connect_database(app.state.database_path)) as db:
        result = client.post('/api/free-practice', headers=HEADERS, json={
            'question_source': 'original', 'question_type': 'code',
            'mode': 'topic', 'theme': 'Synthetic scope', 'count': 1,
        })
        assert result.status_code == 409
        assert result.json()['detail'] == 'Synthetic selection failure'
        assert db.execute('SELECT COUNT(*) FROM daily_plan').fetchone()[0] == 0
        assert db.execute('SELECT COUNT(*) FROM task').fetchone()[0] == 0


@pytest.mark.parametrize(('error', 'status', 'state'), [
    (ValueError('Synthetic generation failure'), 422, None),
    (ModelJobError('Synthetic generation failure'), 502, 'failed'),
    (ModelJobError('Synthetic generation failure', retry_at='2099-01-01'), 429, 'pending'),
])
def test_direct_generation_error_keeps_created_plan_and_error_mapping(monkeypatch, error, status, state):
    def fail(*args, **kwargs):
        raise error

    monkeypatch.setattr('app.plugins.free_practice.free_requests.generate_variants', fail)
    with TestClient(app) as client, closing(connect_database(app.state.database_path)) as db:
        result = client.post('/api/free-practice', headers=HEADERS, json={
            'question_source': 'variant', 'question_type': 'theory', 'count': 1,
        })
        assert result.status_code == status
        assert result.json()['detail'] == 'Synthetic generation failure'
        assert result.json().get('request_state') == state
        assert db.execute('SELECT COUNT(*) FROM daily_plan').fetchone()[0] == 1
        assert db.execute('SELECT COUNT(*) FROM task').fetchone()[0] == 0


def test_batch_selection_failure_keeps_queued_plan_and_sanitizes_value_error(monkeypatch):
    monkeypatch.setattr('app.plugins.free_practice.free_batches.schedule_batch', lambda *a, **k: None)

    def fail(*args, **kwargs):
        raise ValueError('Synthetic private selection detail')

    monkeypatch.setattr('app.plugins.free_practice.free_requests.select_by_description', fail)
    with TestClient(app) as client, closing(connect_database(app.state.database_path)) as db:
        queued = client.post('/api/free-practice/batches', headers=HEADERS, json={
            'question_source': 'original', 'question_type': 'code',
            'mode': 'topic', 'theme': 'Synthetic scope', 'count': 1,
        })
        assert queued.status_code == 200
        assert db.execute('SELECT COUNT(*) FROM daily_plan').fetchone()[0] == 1
        run_batch(app.state.database_path, queued.json()['id'])
        result = batch_state(db, queued.json()['id'])
        assert result['status'] == 'failed'
        assert 'Synthetic private selection detail' not in result['error']
        assert db.execute('SELECT COUNT(*) FROM daily_plan').fetchone()[0] == 1
        assert db.execute('SELECT COUNT(*) FROM task').fetchone()[0] == 0
