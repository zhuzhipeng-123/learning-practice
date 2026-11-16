from contextlib import closing
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.storage.database import connect_database
from tests.learning_fixtures import make_plan, seed_question


@pytest.mark.parametrize('kind', ['code','theory'])
def test_code_composer_only_collects_notes_while_theory_keeps_answer(kind,monkeypatch):
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources', list)
    with TestClient(app) as client:
        with closing(connect_database(app.state.database_path)) as db:
            seed_question(db,kind)
            task=make_plan(db,kind)['id']
        page=client.get(f'/practice/{task}')
        assert page.status_code==200
        assert ('id="answer"' in page.text)==(kind=='theory')
        assert 'id="note"' in page.text
        if kind=='code':
            assert '保存备注和本次自评' in page.text
            now=datetime.now(UTC).isoformat()
            headers={'X-Requested-With':'learning-practice','Idempotency-Key':'note-only'}
            client.post(f'/api/tasks/{task}/attempts',headers=headers,json={'entry_mode':'web','started_at':now}).raise_for_status()
            result=client.post(f'/api/tasks/{task}/code-submit',headers=headers,
                json={'entry_mode':'web','submitted_at':now,'code_self_result':'can_solve','note':'Only my note'})
            assert result.status_code==200,result.text
            with closing(connect_database(app.state.database_path)) as db:
                row=db.execute('SELECT answer_text,note FROM attempt WHERE task_id=?',(task,)).fetchone()
                assert tuple(row)==(None,'Only my note')
            assert '查看本次备注' in client.get(f'/practice/{task}').text


@pytest.mark.parametrize('kind', ['code', 'theory'])
def test_explicit_review_does_not_submit_or_duplicate_learning_records(kind, monkeypatch):
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources', list)
    now = datetime.now(UTC).isoformat()
    headers = {'X-Requested-With': 'learning-practice', 'Idempotency-Key': 'review-only'}
    with TestClient(app) as client:
        with closing(connect_database(app.state.database_path)) as database:
            question = seed_question(database, kind)
            task_id = make_plan(database, kind)['id']
        page = client.get(f'/practice/{task_id}')
        assert 'id="enter-review"' not in page.text
        assert '题目与参考维护' not in page.text and '回到原文对应题目' not in page.text
        body = {'entered_by': 'explicit_click', 'happened_at': now, 'task_id': task_id}
        path = f'/api/questions/{question}/review'
        first = client.post(path, headers=headers, json=body)
        assert first.status_code == 200, first.text
        assert client.post(path, headers=headers, json=body).json() == first.json()
        assert client.post(path, headers={**headers, 'Idempotency-Key': 'review-again'},
                           json=body).json() == first.json()
        with closing(connect_database(app.state.database_path)) as database:
            assert database.execute('SELECT COUNT(*) FROM review_round').fetchone()[0] == 1
            for table in ('attempt', 'valid_review_pass', 'mastery_assessment', 'model_job',
                          'question_exposure', 'answer_exposure'):
                assert database.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0] == 0
            assert database.execute('SELECT status FROM task WHERE id=?',
                                    (task_id,)).fetchone()[0] == 'pending'
        page = client.get(f'/practice/{task_id}')
        assert '巩固中' in page.text or '已在复习库' in page.text
        assert '只加入复习，不提交作答' not in page.text


def test_code_answer_and_note_are_saved_separately_and_revealed_explicitly(monkeypatch, tmp_path):
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources', list)
    now = datetime.now(UTC).isoformat()
    headers = {'X-Requested-With': 'learning-practice', 'Idempotency-Key': 'code-answer'}
    answer, note = 'def solve():\n    return "<saved-code>"', '还需要复习边界条件'
    with TestClient(app) as client:
        with closing(connect_database(app.state.database_path)) as database:
            question = seed_question(database, 'code')
            task_id = make_plan(database, 'code')['id']
        client.post(f'/api/tasks/{task_id}/attempts', headers=headers,
                    json={'entry_mode': 'web', 'started_at': now}).raise_for_status()
        path = f'/api/tasks/{task_id}/code-submit'
        body = {'entry_mode': 'web', 'submitted_at': now, 'code_self_result': 'cannot_solve',
                'mastery_level': 'vague', 'answer_text': answer, 'note': note}
        first = client.post(path, headers=headers, json=body)
        assert first.status_code == 200, first.text
        assert client.post(path, headers=headers, json=body).json() == first.json()
        assert client.post(path, headers=headers,
                           json={**body, 'answer_text': 'changed'}).status_code == 409
        with closing(connect_database(app.state.database_path)) as database:
            row = database.execute('SELECT * FROM attempt WHERE task_id=?', (task_id,)).fetchone()
            assert row['answer_text'] == answer and row['note'] == note
            assert row['answer_exposed_at'] is None
            assert database.execute('SELECT COUNT(*) FROM valid_review_pass').fetchone()[0] == 0
        for url in (f'/practice/{task_id}', f'/questions/{question}/history', '/review'):
            page = client.get(url)
            assert page.status_code == 200
            assert note not in page.text and '<saved-code>' not in page.text
        saved = client.post(f'/api/tasks/{task_id}/saved-answer', headers=headers).json()
        assert saved['answer_text'] == answer and saved['note'] == note
        assert '查看本次记录' in client.get(f'/questions/{question}/history').text
        bundled = client.post(f'/api/tasks/{task_id}/expose-answer', headers=headers,
                              json={'exposed_at': now, 'include_saved': True}).json()
        assert bundled['reference_text'] and 'saved_record' not in bundled
        from app.core.exports import export_learning_data
        from scripts.restore_backup import restore_backup
        with closing(connect_database(app.state.database_path)) as database:
            archive = export_learning_data(database, tmp_path / 'records.zip',
                                           app.state.database_path.parent / 'media')
            before = tuple(database.execute('SELECT * FROM attempt WHERE task_id=?', (task_id,)).fetchone())
        restore_backup(archive, tmp_path / 'restored')
        with closing(connect_database(tmp_path / 'restored/learning.db')) as database:
            assert tuple(database.execute('SELECT * FROM attempt WHERE task_id=?', (task_id,)).fetchone()) == before
