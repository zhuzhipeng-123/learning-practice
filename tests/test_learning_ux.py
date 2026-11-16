from contextlib import closing
from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from app.learning.review_schedule import create_policy
from app.main import app
from app.storage.database import connect_database
from tests.learning_fixtures import NOW, attempt, publish_paths, review, task

HEADERS = {'X-Requested-With': 'learning-practice'}


def test_search_matches_source_and_exact_private_attempt_without_rendering_answers():
    with TestClient(app) as client, closing(connect_database(app.state.database_path)) as db:
        question = publish_paths(db, ['搜索测试'])[0]['id']
        db.execute("UPDATE question_version SET reference_text='shared keyword SOURCE BODY' WHERE question_id=?",
                   (question,))
        older = attempt(db, question, answer='PRIVATE OLD ANSWER')
        newer = attempt(db, question, answer='PRIVATE NEW ANSWER')
        draft = attempt(db, question, answer='shared keyword private draft', draft=True)
        task_id = db.execute('SELECT task_id FROM attempt WHERE id=?', (older,)).fetchone()[0]
        db.execute('UPDATE attempt SET task_id=? WHERE id=?', (task_id, newer))
        db.execute("UPDATE attempt SET note='shared keyword PRIVATE NOTE' WHERE id=?", (older,))
        db.commit()

        response = client.get('/search', params={'q': 'shared keyword'})
        assert response.status_code == 200
        assert '来源原文 · 题目' in response.text and '我的记录' in response.text
        assert older in response.text and newer not in response.text and draft not in response.text
        assert 'SOURCE BODY' not in response.text and 'PRIVATE NOTE' not in response.text
        assert not db.execute('SELECT 1 FROM answer_exposure').fetchone()
        assert older not in client.get('/search', params={'q': 'shared keyword', 'scope': 'source'}).text
        assert 'data-record-note' in response.text and 'data-open-record' not in response.text
        assert f'/practice/{task_id}?record={older}#practice-tools' in response.text
        page = client.get(f'/practice/{task_id}', params={'record': older})
        assert f'data-record-id="{older}"' in page.text and 'PRIVATE OLD ANSWER' not in page.text
        assert 'SOURCE BODY' not in page.text and not db.execute('SELECT 1 FROM answer_exposure').fetchone()
        note = client.post(f'/api/tasks/{task_id}/saved-answer',
                           params={'attempt_id': older, 'note_only': 'true'}, headers=HEADERS)
        assert note.json() == {'note': 'shared keyword PRIVATE NOTE'}
        assert db.execute('SELECT attempt_id FROM answer_exposure').fetchone()[0] == older
        opened = client.post(f'/api/tasks/{task_id}/expose-answer', headers=HEADERS,
                             json={'exposed_at': datetime.now(UTC).isoformat(), 'include_saved': True,
                                   'record_id': older})
        assert opened.json()['saved_record']['answer_text'] == 'PRIVATE OLD ANSWER'
        assert opened.json()['reference_text'] == 'shared keyword SOURCE BODY'
        assert 'note' not in opened.json()['saved_record']
        assert db.execute('SELECT attempt_id FROM answer_exposure').fetchone()[0] == older
        assert client.post(f'/api/tasks/{task_id}/saved-answer', params={'attempt_id': draft},
                           headers=HEADERS).status_code == 404


def test_raw_synced_document_search_links_to_matching_block():
    with TestClient(app) as client, closing(connect_database(app.state.database_path)) as db:
        publish_paths(db, ['搜索测试'])
        db.execute("UPDATE source SET wiki_url='https://example.feishu.cn/docx/Source1' WHERE id='classify-source'")
        db.execute(
            "UPDATE source_snapshot SET blocks_json=? WHERE source_id='classify-source'",
            ('[{"block_id":"note-1","children":[],"text":{"elements":[{"text_run":{"content":"未分类笔记命中 私有正文"}}]}}]',),
        )
        db.commit()
        response = client.get('/search', params={'q': '未分类笔记命中'})
        assert 'https://example.feishu.cn/docx/Source1#note-1' in response.text
        assert '私有正文' not in response.text


def test_review_practice_shows_prior_note_separately_from_the_reference_and_answer():
    with TestClient(app) as client, closing(connect_database(app.state.database_path)) as db:
        question = publish_paths(db, ['复习题'])[0]['id']
        db.execute("UPDATE question_version SET reference_text='Frozen theory reference' WHERE question_id=?",
                   (question,))
        attempt(db, question, answer='Prior submitted answer')
        next_task = task(db, question, NOW + timedelta(days=1))
        db.execute("UPDATE task SET status='pending',started_at=NULL,completed_at=NULL WHERE id=?", (next_task,))
        db.commit()
        page = client.get(f'/practice/{next_task}')
        assert '查看上次备注' in page.text and '查看参考与历史回答' in page.text
        assert 'Prior submitted answer' not in page.text and 'PRIVATE NOTE' not in page.text
        path = f'/api/tasks/{next_task}'
        note = client.post(path + '/previous-note', headers=HEADERS)
        assert note.json()['note'] == 'PRIVATE NOTE' and 'answer_text' not in note.json()
        stamp = datetime.now(UTC).isoformat()
        client.post(path + '/attempts', headers=HEADERS,
                    json={'entry_mode': 'web', 'started_at': stamp}).raise_for_status()
        opened = client.post(path + '/expose-answer', headers=HEADERS,
                             json={'exposed_at': stamp, 'include_saved': True})
        assert opened.json()['saved_record']['answer_text'] == 'Prior submitted answer'
        assert opened.json()['reference_text'] == 'Frozen theory reference'
        assert db.execute('SELECT answer_exposed_at FROM attempt WHERE task_id=?', (next_task,)).fetchone()[0]


def test_history_uses_frozen_schedule_and_review_return_accepts_local_review_only():
    with TestClient(app) as client, closing(connect_database(app.state.database_path)) as db:
        question = publish_paths(db, ['复习历史'])[0]['id']
        old = review(db, question, status='ended', reason='criteria_met')
        current = review(db, question)
        create_policy(db, current, datetime(2026, 10, 20, tzinfo=UTC))
        identity = attempt(db, question, round_id=current)
        task_id = db.execute('SELECT task_id FROM attempt WHERE id=?', (identity,)).fetchone()[0]
        db.commit()
        assert old != current
        history = client.get(f'/questions/{question}/history').text
        assert '连续独立通过 0 / 3 天' in history and '旧规则有效通过 0 / 5 次' in history
        assert '秋招页' not in history and '+00:00' not in history
        back = f'/review?view=suggested&amp;mastery=all#review-item-{current}'
        practice = client.get(f'/practice/{task_id}', params={'return_to': back.replace('&amp;', '&')})
        assert f'data-review-return="{back}"' in practice.text
        external = client.get(f'/practice/{task_id}', params={'return_to': '//invalid.example/review'})
        assert 'data-review-return' not in external.text


def test_backup_overview_detects_new_ratings_and_keeps_verification_after_reopen():
    with TestClient(app) as client:
        assert client.get('/api/exports/status').json()['records'] == 'no_backup'
        assert client.post('/api/exports', headers=HEADERS).status_code == 200
        assert client.post('/api/exports/verify', headers=HEADERS).status_code == 200
        initial = client.get('/api/exports/status').json()
        assert initial['backup_at'] and initial['verified_at'] and initial['verified_latest']
        assert initial['records'] == 'same_counts'
        rating = {'exercise': 4, 'study': 8, 'life': 5, 'expected_revision': 0}
        assert client.put('/api/checkins/2026-11-01', json=rating,
                          headers={**HEADERS, 'Idempotency-Key': 'new-ux-rating'}).status_code == 200
        assert client.get('/api/exports/status').json()['records'] == 'new_records'
    with TestClient(app) as client:
        assert client.get('/api/exports/status').json()['verified_at'] == initial['verified_at']




def test_backup_overview_detects_submission_to_existing_attempt():
    with TestClient(app) as client, closing(connect_database(app.state.database_path)) as db:
        question = publish_paths(db, ['备份中的草稿'])[0]['id']
        identity = attempt(db, question, draft=True)
        db.commit()
        assert client.post('/api/exports', headers=HEADERS).status_code == 200
        backup = client.get('/api/exports/status').json()
        assert backup['records'] == 'same_counts'
        submitted_at = datetime.fromisoformat(backup['backup_at']) + timedelta(seconds=1)
        db.execute('UPDATE attempt SET submitted_at=? WHERE id=?', (submitted_at.isoformat(), identity))
        db.commit()
        assert client.get('/api/exports/status').json()['records'] == 'new_records'


def test_native_conflict_reloads_baseline_without_replacing_input(database, tmp_path, monkeypatch):
    import tkinter
    from tkinter import messagebox, ttk

    from app.learning.checkin import read_checkin, save_checkin
    from scripts.daily_checkin import show_window

    day = '2026-11-01'
    ratings = {'exercise': 3, 'study': 4, 'life': 5}
    save_checkin(database, day, ratings, 'first', 0, 'first')
    buttons, errors, confirmations = {}, [], []

    class Widget:
        def __init__(self, *args, value='', text='', command=None, **kwargs):
            self.value = value
            self.visible = False
            self.command = command
            if command:
                buttons[text] = self

        def __getattr__(self, name):
            return lambda *args, **kwargs: None

        def pack(self, **kwargs):
            self.visible = True

        def pack_forget(self):
            self.visible = False

        def insert(self, at, text):
            self.value = 'local draft'

        def get(self, *args):
            return self.value

        def set(self, value):
            self.value = value

        def mainloop(self):
            scenario()

    def scenario():
        save_checkin(database, day, {**ratings, 'study': 9}, 'saved in browser', 1, 'browser')
        buttons['保存'].command()
        assert errors and buttons['读取最新记录并核对'].visible
        buttons['读取最新记录并核对'].command()
        assert 'saved in browser' in confirmations[0]
        assert read_checkin(database, day)['note'] == 'saved in browser'
        buttons['保存'].command()

    monkeypatch.setattr(tkinter, 'Tk', Widget)
    for name in ('Text', 'StringVar'):
        monkeypatch.setattr(tkinter, name, Widget)
    for name in ('Button', 'Frame', 'Label', 'Spinbox'):
        monkeypatch.setattr(ttk, name, Widget)
    monkeypatch.setattr(messagebox, 'showerror', lambda title, text, **kw: errors.append(text))
    monkeypatch.setattr(messagebox, 'askokcancel', lambda title, text, **kw: confirmations.append(text) or True)

    show_window(database, day, tmp_path / 'draft.json')
    final = read_checkin(database, day)
    assert final['revision'] == 3 and final['note'] == 'local draft' and final['study'] == 4


def test_reminder_query_distinguishes_actual_schedule_and_saved_time(monkeypatch):
    import os
    from subprocess import CompletedProcess

    from app.routes.checkin import inspect_reminder

    if os.name != 'nt':
        assert inspect_reminder('22:30')['state'] == 'unsupported'
        return

    def scheduler(args, **options):
        assert args[-2:] == ['-Action', 'Inspect']
        return CompletedProcess(args, 0, stdout=b'{"state":"enabled","time":"22:30","next_run":null}')

    monkeypatch.setattr('app.routes.checkin.subprocess.run', scheduler)
    assert inspect_reminder('22:30')['state'] == 'enabled'
    assert inspect_reminder('23:00')['state'] == 'mismatch'
