from datetime import UTC, date, datetime

from fastapi.testclient import TestClient

from app.learning.sync import publish_snapshot
from app.main import app
from app.plugins.sources.bootstrap import register_initial_sources
from app.storage.database import connect_database
from tests.test_practice_review import seed_question
from tests.test_sync import blocks, draft


def test_api_plan_and_code_submission_flow(monkeypatch) -> None:
    monkeypatch.setattr('app.plugins.today.api.local_today', lambda: date(2026, 9, 11))
    monkeypatch.setattr('app.plugins.today.current_practice.local_today', lambda: date(2026, 9, 11))
    monkeypatch.setattr('app.learning.lifecycle.local_today', lambda: date(2026, 9, 11))
    with TestClient(app) as client:
        database = connect_database(app.state.database_path)
        try:
            register_initial_sources(database)
            publish_snapshot(database, "source-code", "1", "1", blocks(), [draft()], "v1")
        finally:
            database.close()
        plan_response = client.post(
            "/api/plans",
            headers={
                "Idempotency-Key": "api-plan",
                "X-Requested-With": "learning-practice",
            },
            json={
                "plan_date": "2026-09-11",
                "code_target": 1,
                "theory_target": 0,
                "module_quotas": {},
            },
        )
        assert plan_response.status_code == 200
        task_id = plan_response.json()["tasks"][0]["id"]
        now = datetime(2026, 9, 11, 8, tzinfo=UTC).isoformat()
        start_response = client.post(
            f"/api/tasks/{task_id}/attempts",
            headers={"X-Requested-With": "learning-practice"},
            json={"entry_mode": "daily", "started_at": now},
        )
        submit_response = client.post(
            f"/api/tasks/{task_id}/code-submit",
            headers={
                "Idempotency-Key": "api-submit",
                "X-Requested-With": "learning-practice",
            },
            json={
                "submitted_at": now,
                "entry_mode": "daily",
                "code_self_result": "cannot_solve",
                "note": "需要复习",
            },
        )

    assert start_response.status_code == 200
    assert submit_response.status_code == 200
    assert submit_response.json()["task_completed"] is True
    assert submit_response.json()["review_round_id"] is not None


def test_cross_origin_write_is_rejected() -> None:
    with TestClient(app) as client:
        response = client.post(
            "/api/sources/bootstrap",
            headers={"Origin": "https://attacker.example"},
        )
        different_scheme = client.post(
            "/api/sources/bootstrap",
            headers={"Origin": "https://testserver"},
        )
        same_origin = client.post(
            "/api/sources/bootstrap",
            headers={"Origin": "http://testserver"},
        )

    assert response.status_code == 403
    assert different_scheme.status_code == 403
    assert same_origin.status_code == 200


def test_invalid_origin_shapes_are_rejected_cleanly() -> None:
    with TestClient(app, raise_server_exceptions=False) as client:
        for origin in ('http://user@testserver', 'http://testserver/other', 'http://testserver:bad'):
            response = client.post('/api/sources/bootstrap', headers={'Origin': origin})
            assert response.status_code == 403, origin


def test_malformed_host_authorities_are_rejected() -> None:
    with TestClient(app, raise_server_exceptions=False) as client:
        for host in ('', 'user@testserver', 'testserver:bad', 'testserver:99999',
                     'evil.example@testserver'):
            response = client.get('/health', headers={'Host': host})
            assert response.status_code == 400, host
        duplicate = client.get('/health', headers=[('Host', 'testserver'),
                                                   ('Host', 'evil.example')])
        assert duplicate.status_code == 400


def test_test_client_host_is_not_allowed_on_a_real_listener_scope() -> None:
    async def real_listener(scope, receive, send):
        if scope['type'] == 'http':
            scope = {**scope, 'server': ('127.0.0.1', 8000),
                     'client': ('127.0.0.1', 51000)}
        await app(scope, receive, send)

    with TestClient(real_listener) as client:
        assert client.get('/health', headers={'Host': 'testserver'}).status_code == 400
        assert client.get('/health', headers={'Host': '127.0.0.1:8000'}).status_code == 200


def test_correction_source_validation_allows_editing_after_rejection(monkeypatch):
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources', list)
    with TestClient(app) as client:
        database = connect_database(app.state.database_path)
        question = seed_question(database, 'theory')
        version = database.execute('SELECT current_version_id FROM question WHERE id=?', (question,)).fetchone()[0]
        database.close()
        path = f'/api/versions/{version}/correction'
        headers = {'X-Requested-With': 'learning-practice', 'Idempotency-Key': 'bad-source'}
        body = {'content': '一份附有出处的合成校正内容。',
                'sources': ['https://user@example.test/evidence'], 'expected_id': ''}
        rejected = client.put(path, headers=headers, json=body)
        assert rejected.status_code == 422
        assert 'HTTPS 来源' in rejected.json()['detail']
        accepted = client.put(path, headers={**headers, 'Idempotency-Key': 'fixed-source'},
                              json={**body, 'sources': ['https://example.test/evidence']})
        assert accepted.status_code == 200
        assert accepted.json()['sources'] == ['https://example.test/evidence']


def test_bootstrap_source_count_is_total_and_repeated_calls_are_idempotent(database, monkeypatch):
    from app.plugins.sources.api import bootstrap_sources

    database.execute("INSERT INTO source(id,document_id,wiki_url,question_type) "
                     "VALUES ('manual','manual-doc','https://example.test/manual','code')")
    database.commit()
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources', lambda: [
        ['configured-code', 'code-doc', 'https://example.test/code', 'code'],
        ['configured-theory', 'theory-doc', 'https://example.test/theory', 'theory'],
    ])
    assert bootstrap_sources(database) == {'status': 'ok', 'source_count': 3}
    assert bootstrap_sources(database) == {'status': 'ok', 'source_count': 3}
    assert database.execute('SELECT COUNT(*) FROM source').fetchone()[0] == 3
