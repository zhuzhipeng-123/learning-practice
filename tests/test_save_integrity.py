"""Disk persistence, transactional failure and exact learning-record ownership."""
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.learning.learning_clock import local_today
from app.learning.review import enter_review
from app.learning.task_allocation import add_tasks, ensure_daily_plan
from app.main import app
from app.storage.database import connect_database
from tests.learning_fixtures import new_version
from tests.test_student_workflow import pool

HEADERS = {'X-Requested-With': 'learning-practice'}


def seed_pair(kind, origin='daily'):
    with closing(connect_database(app.state.database_path)) as db:
        pool(db, 2, kind)
        rows = db.execute('SELECT q.id,v.id version_id,v.review_basis_id FROM question q '
                          'JOIN question_version v ON v.id=q.current_version_id ORDER BY q.rowid').fetchall()
        # Titles are deliberately identical: ownership must use stable identities.
        db.execute("UPDATE question_version SET prompt='Same title, different identity'")
        plan = ensure_daily_plan(db, local_today(), 'integrity-plan')
        result = []
        for i, row in enumerate(rows):
            if origin == 'review':
                enter_review(db, row['id'], row['review_basis_id'], 'manual', datetime.now(UTC) - timedelta(days=2))
            task = add_tasks(db, plan['plan_id'], [row['id']], origin, f'integrity-task-{i}')['created_task_ids'][0]
            result.append({**dict(row), 'task': task})
        db.commit()
        return result


def body_for(mode, marker):
    body = {'entry_mode': 'web', 'submitted_at': datetime.now(UTC).isoformat(),
            'note': '备注\n' + marker + ' <script>literal</script> 😀'}
    if mode.startswith('code'):
        body.update(code_self_result='can_solve' if mode == 'code_can' else 'cannot_solve')
    elif mode == 'theory':
        body.update(answer_text='独立回答\n' + marker + ' <answer> & 😀')
    else:
        body.update(mastery_level='unknown')
    return body


def save(client, item, mode, body, key):
    endpoint = 'code' if mode.startswith('code') else mode
    return client.post(f"/api/tasks/{item['task']}/{endpoint}-submit",
                       headers={**HEADERS, 'Idempotency-Key': key}, json=body)


def start(client, item):
    result = client.post(f"/api/tasks/{item['task']}/attempts", headers=HEADERS,
                         json={'entry_mode': 'web', 'started_at': datetime.now(UTC).isoformat()})
    assert result.status_code == 200, result.text


def disk_rows(path, sql, params=()):
    with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)) as db:
        return db.execute(sql, params).fetchall()


@pytest.mark.parametrize('origin', ['daily', 'free_practice', 'review'])
@pytest.mark.parametrize('mode', ['code_can', 'code_cannot', 'theory', 'unable'])
def test_saved_fields_survive_serving_restart_and_reopen_under_exact_task(monkeypatch, origin, mode):
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources', list)
    kind = 'code' if mode.startswith('code') else 'theory'
    with TestClient(app) as client:
        item, sibling = seed_pair(kind, origin)
        path = app.state.database_path
        start(client, item)
        body = body_for(mode, item['task'])
        first = save(client, item, mode, body, 'integrity-save')
        assert first.status_code == 200, first.text
        assert save(client, item, mode, body, 'integrity-save').json() == first.json()
        assert save(client, sibling, mode, body, 'integrity-save').status_code == 409
    # Inspect a separate, read-only disk connection after the entire serving lifetime ended.
    row, = disk_rows(path, 'SELECT id,question_version_id,submitted_at,answer_text,code_self_result,note '
                          'FROM attempt WHERE task_id=?', (item['task'],))
    assert row[0] == first.json()['attempt_id'] and row[1] == item['version_id'] and row[2]
    assert row[3:] == (body.get('answer_text'), body.get('code_self_result'), body['note'])
    assert disk_rows(path, 'SELECT status FROM task WHERE id=?', (item['task'],)) == [('completed',)]
    assert disk_rows(path, 'SELECT id FROM attempt WHERE task_id=?', (sibling['task'],)) == []
    with TestClient(app) as client:
        page = client.get(f"/practice/{item['task']}")
        assert page.status_code == 200 and body['note'] not in page.text
        revealed = client.post(f"/api/tasks/{item['task']}/saved-answer", headers=HEADERS)
        assert revealed.status_code == 200, revealed.text
        assert {k: revealed.json()[k] for k in ('note', 'answer_text', 'code_self_result')} == {
            'note': body['note'], 'answer_text': body.get('answer_text'), 'code_self_result': body.get('code_self_result')}
        assert client.post(f"/api/tasks/{sibling['task']}/saved-answer", headers=HEADERS).status_code == 404
        history = client.get(f"/questions/{item['id']}/history")
        assert f"/practice/{item['task']}" in history.text and f"/practice/{sibling['task']}" not in history.text
        assert body['note'] not in history.text
        assert save(client, item, mode, body, 'integrity-save').json() == first.json()


@pytest.mark.parametrize('mode', ['code_can', 'code_cannot', 'theory', 'unable'])
def test_receipt_write_failure_rolls_back_every_learning_write_before_retry(monkeypatch, mode):
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources', list)
    with TestClient(app, raise_server_exceptions=False) as client:
        item, _ = seed_pair('code' if mode.startswith('code') else 'theory')
        start(client, item)
        body = body_for(mode, 'late failure')
        with closing(connect_database(app.state.database_path)) as db:
            tables = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
            def snapshot():
                return {name: [tuple(r) for r in db.execute(f'SELECT rowid,* FROM "{name}" ORDER BY rowid')] for name in tables}
            before = snapshot()
            db.execute("CREATE TRIGGER fail_save_receipt BEFORE INSERT ON idempotency_record "
                       "WHEN NEW.operation='submit' BEGIN SELECT RAISE(ABORT,'synthetic late failure'); END")
            db.commit()
            failed = save(client, item, mode, body, 'failed-save')
            assert failed.status_code >= 500
            assert snapshot() == before
            db.execute('DROP TRIGGER fail_save_receipt')
            db.commit()
        retry = save(client, item, mode, body, 'failed-save')
        assert retry.status_code == 200, retry.text
        assert save(client, item, mode, body, 'failed-save').json() == retry.json()
        assert disk_rows(app.state.database_path, 'SELECT COUNT(*) FROM attempt WHERE task_id=? AND submitted_at IS NOT NULL', (item['task'],)) == [(1,)]


@pytest.mark.parametrize('mode', ['code_can', 'theory'])
def test_parallel_save_and_replay_cannot_cross_two_identically_named_questions(monkeypatch, mode):
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources', list)
    with TestClient(app) as client:
        first, second = seed_pair('code' if mode == 'code_can' else 'theory')
        for item in (first, second):
            start(client, item)
        bodies = [body_for(mode, item['task']) for item in (first, second)]
        requests = [(first, bodies[0], 'parallel-first'), (second, bodies[1], 'parallel-second'),
                    (first, bodies[0], 'parallel-first')]
        with ThreadPoolExecutor(max_workers=3) as executor:
            responses = list(executor.map(lambda args: save(client, args[0], mode, args[1], args[2]), requests))
        assert all(response.status_code == 200 for response in responses)
        assert responses[0].json() == responses[2].json()
        assert responses[0].json()['attempt_id'] != responses[1].json()['attempt_id']
        for item, body in zip((first, second), bodies, strict=True):
            assert disk_rows(app.state.database_path, 'SELECT answer_text,note FROM attempt WHERE task_id=?', (item['task'],)) == [(body.get('answer_text'), body['note'])]


@pytest.mark.parametrize('mode', ['code_can', 'theory'])
def test_saving_after_source_version_change_keeps_original_attempt_location(monkeypatch, mode):
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources', list)
    with TestClient(app) as client:
        item, _ = seed_pair('code' if mode == 'code_can' else 'theory')
        start(client, item)
        with closing(connect_database(app.state.database_path)) as db:
            version = new_version(db, item['id'])
            db.commit()
        response = save(client, item, mode, body_for(mode, 'frozen original'), 'frozen-save')
        assert response.status_code == 200, response.text
        assert disk_rows(app.state.database_path, 'SELECT question_version_id FROM attempt WHERE id=?', (response.json()['attempt_id'],)) == [(item['version_id'],)]
        assert disk_rows(app.state.database_path, 'SELECT current_version_id FROM question WHERE id=?', (item['id'],)) == [(version,)]


@pytest.mark.parametrize('kind', ['code', 'theory'])
def test_interview_answers_and_optional_assessment_reopen_under_exact_session(monkeypatch, kind):
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources', list)
    saved = []
    with TestClient(app) as client:
        items = seed_pair(kind, 'interview')
        for index, item in enumerate(items):
            now = datetime.now(UTC).isoformat()
            response = client.post('/api/interviews', headers=HEADERS, json={'task_id': item['task'], 'created_at': now})
            assert response.status_code == 200
            session = response.json()['session_id']
            body = {'role': 'user', 'content': f'Exact session answer {index} 😀', 'created_at': now}
            headers = {**HEADERS, 'Idempotency-Key': f'interview-answer-{index}'}
            result = client.post(f'/api/interviews/{session}/turns', headers=headers, json=body)
            assert result.status_code == 200
            assert client.post(f'/api/interviews/{session}/turns', headers=headers, json=body).json() == result.json()
            saved.append((session, body['content']))
        if kind == 'code':
            assessment = client.post(f'/api/interviews/{saved[0][0]}/code-assessment', headers={**HEADERS, 'Idempotency-Key': 'interview-self'},
                                     json={'result': 'cannot_solve', 'note': 'Exact self-assessment note'})
            assert assessment.status_code == 200
            assert disk_rows(app.state.database_path, 'SELECT task_id,note,entry_mode FROM attempt WHERE id=?', (assessment.json()['attempt_id'],)) == [(items[0]['task'], 'Exact self-assessment note', 'interview')]
    with TestClient(app) as client:
        for session, content in saved:
            response = client.get(f'/api/interviews/{session}/conversation')
            assert response.status_code == 200
            assert [turn['content'] for turn in response.json()['turns']] == [content]


@pytest.mark.parametrize('mode', ['code_can', 'code_cannot', 'theory', 'unable'])
def test_submission_identity_and_time_are_server_owned(monkeypatch, mode):
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources', list)
    fixed = datetime.now(UTC) + timedelta(seconds=5)

    class ServerClock:
        @staticmethod
        def now(zone):
            assert zone is UTC
            return fixed

    monkeypatch.setattr('app.routes.api.datetime', ServerClock)
    with TestClient(app) as client:
        item, sibling = seed_pair('code' if mode.startswith('code') else 'theory')
        start(client, item)
        body = {**body_for(mode, 'server-owned-fields'),
                'submitted_at': '2000-01-01T00:00:00+00:00',
                'task_id': sibling['task'], 'request_key': 'untrusted-body-key',
                'answer_exposed_at': '2000-01-01T00:00:00+00:00'}
        if mode.startswith('code'):
            body['answer_text'] = 'optional code answer'
        first = save(client, item, mode, body, 'server-owned-save')
        assert first.status_code == 200, first.text
        assert save(client, item, mode, body, 'server-owned-save').json() == first.json()
        row, = disk_rows(app.state.database_path,
                         'SELECT task_id,submitted_at,answer_text,note,answer_exposed_at FROM attempt '
                         'WHERE id=?', (first.json()['attempt_id'],))
        assert row == (item['task'], fixed.isoformat(), body.get('answer_text'), body['note'], None)
        assert disk_rows(app.state.database_path, 'SELECT id FROM attempt WHERE task_id=?',
                         (sibling['task'],)) == []
