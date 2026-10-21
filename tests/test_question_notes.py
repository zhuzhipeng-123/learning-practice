from contextlib import closing
from datetime import UTC, date, datetime

import pytest
from fastapi.testclient import TestClient

from app.learning.review import enter_review
from app.main import app
from app.storage.database import connect_database
from tests.test_practice_review import make_plan, seed_question


@pytest.mark.parametrize('origin', ['daily', 'review'])
@pytest.mark.parametrize('kind', ['code', 'theory', 'unable'])
def test_personal_note_survives_submission_retry_and_reopen(origin, kind, monkeypatch):
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources', list)
    monkeypatch.setattr('app.learning.lifecycle.local_today', lambda: date(2026, 9, 11))
    headers = {'X-Requested-With': 'learning-practice', 'Idempotency-Key': 'personal-note'}
    now = datetime.now(UTC)
    note = '不会原因：边界条件没想清楚。\n补充说明：下次先画图。 <script>literal</script>'
    with TestClient(app) as client:
        with closing(connect_database(app.state.database_path)) as database:
            question = seed_question(database, 'code' if kind == 'code' else 'theory')
            task = make_plan(database, 'code' if kind == 'code' else 'theory')
            task_id = task['id']
            if origin == 'review':
                basis = database.execute('SELECT review_basis_id FROM question_version WHERE id=?',
                                         (task['question_version_id'],)).fetchone()[0]
                enter_review(database, question, basis, 'test', now)
                database.execute("UPDATE task SET origin='review' WHERE id=?", (task_id,))
                database.commit()
        page = client.get(f'/practice/{task_id}')
        assert page.status_code == 200
        assert 'id="note"' in page.text
        assert client.post(f'/api/tasks/{task_id}/attempts', headers=headers,
                           json={'entry_mode': 'web', 'started_at': now.isoformat()}).status_code == 200
        body = {'entry_mode': 'web', 'submitted_at': now.isoformat(), 'note': note}
        if kind == 'code':
            body.update(code_self_result='cannot_solve', mastery_level='vague')
        elif kind == 'unable':
            body.update(mastery_level='unknown')
        else:
            body.update(answer_text='这是独立保存的答文，不是备注。')
        path = f'/api/tasks/{task_id}/{kind}-submit'
        response = client.post(path, headers=headers, json=body)
        assert response.status_code == 200, response.text
        assert client.post(path, headers=headers, json=body).json() == response.json()
        with closing(connect_database(app.state.database_path)) as database:
            attempt = database.execute('SELECT * FROM attempt WHERE task_id=?', (task_id,)).fetchone()
            assert attempt['note'] == note
            assert attempt['code_self_result'] == ('cannot_solve' if kind == 'code' else None)
            assert attempt['answer_text'] == (body.get('answer_text'))
            assert database.execute('SELECT COUNT(*) FROM attempt WHERE task_id=?', (task_id,)).fetchone()[0] == 1
        assert note not in client.get(f'/practice/{task_id}').text
        saved = client.post(f'/api/tasks/{task_id}/saved-answer', headers=headers).json()
        assert saved['note'] == note
        assert client.post(path, headers=headers, json={**body, 'note': 'changed'}).status_code == 409
        assert client.get(f'/questions/{question}/history').status_code == 200
