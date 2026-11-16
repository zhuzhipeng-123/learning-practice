import json
from contextlib import closing
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.core.exports import export_learning_data
from app.domain import Submission
from app.learning.daily_context import daily_contexts, read_previous_note
from app.learning.learning_clock import local_today
from app.learning.practice import start_attempt, submit_code, submit_unable
from app.main import app
from app.plugins.today.current_practice import draw_daily_batch
from app.plugins.today.tasks import create_daily_plan
from app.storage.database import connect_database
from scripts.restore_backup import restore_backup
from tests.helpers import disable
from tests.learning_fixtures import pool


def old_question(database, note, kind='code'):
    pool(database,1,kind)
    plan = create_daily_plan(database,date(2026,9,1),int(kind=='code'),int(kind=='theory'),{},'old-plan')
    task = plan['tasks'][0]['id']
    now = datetime(2026,9,1,12,tzinfo=UTC)
    start_attempt(database,task,'web',now)
    (submit_code if kind=='code' else submit_unable)(database,Submission(task,'old-submit',now,'web',
        code_self_result='cannot_solve' if kind=='code' else None,mastery_level='unknown',note=note))
    return task


@pytest.mark.parametrize('kind', ['code','theory'])
@pytest.mark.parametrize('note', ['private-prior-note <img src=x onerror=alert(1)>',None,'   '])
def test_frozen_prior_note_only_and_exposure(database, kind, note):
    old = old_question(database,note,kind)
    batch = draw_daily_batch(database,local_today(),int(kind=='code'),int(kind=='theory'),{},'new-plan','')
    task_id = batch['task_ids'][0]
    context = batch['daily_contexts'][task_id]
    assert context['kind']=='old'
    assert note is None or note not in json.dumps(batch)
    before = database.total_changes
    task = database.execute('SELECT * FROM task WHERE id=?',(task_id,)).fetchone()
    assert daily_contexts(database,[task])[task_id]==context
    assert database.total_changes==before
    # Completing this task never changes the frozen source or label.
    now = datetime.now(UTC)
    start_attempt(database,task_id,'web',now)
    (submit_code if kind=='code' else submit_unable)(database,Submission(task_id,'new-submit',now,'web',
        code_self_result='cannot_solve' if kind=='code' else None,mastery_level='unknown',note='current-note'))
    result = read_previous_note(database,task_id)
    assert result['note']==(note if note and note.strip() else None)
    assert result['previous_attempt_id']==database.execute('SELECT id FROM attempt WHERE task_id=?',(old,)).fetchone()[0]
    assert 'answer_text' not in result and 'reference_text' not in result
    assert result['exposed']==bool(note and note.strip())
    assert database.execute('SELECT COUNT(*) FROM question_exposure').fetchone()[0]==int(result['exposed'])
    assert draw_daily_batch(database,local_today(),int(kind=='code'),int(kind=='theory'),{},'new-plan','')==batch


def test_legacy_classification_uses_allocation_time_and_exact_utc(database):
    old_question(database,'earlier')
    batch = draw_daily_batch(database,local_today(),1,0,{},'new-plan','')
    task_id = batch['task_ids'][0]
    database.execute("DELETE FROM idempotency_record WHERE request_key='new-plan'")
    task = dict(database.execute('SELECT * FROM task WHERE id=?',(task_id,)).fetchone())
    before = database.total_changes
    assert daily_contexts(database,[task])[task_id]['kind']=='old'
    task['created_at']='2026-09-01T11:59:59.999999+00:00'
    assert daily_contexts(database,[task])[task_id]['kind']=='new'
    task['created_at']='2026-09-01T20:00:00+08:00'
    assert daily_contexts(database,[task])[task_id]['kind']=='old'
    assert database.total_changes==before


def test_new_label_survives_completion(database):
    pool(database,1,'code')
    batch = draw_daily_batch(database,local_today(),1,0,{},'fresh','')
    task_id=batch['task_ids'][0]
    now=datetime.now(UTC)
    start_attempt(database,task_id,'web',now)
    submit_code(database,Submission(task_id,'submit',now,'web',code_self_result='cannot_solve',mastery_level='unknown',note='new-note'))
    task=database.execute('SELECT * FROM task WHERE id=?',(task_id,)).fetchone()
    assert daily_contexts(database,[task])[task_id]['kind']=='new'
    with pytest.raises(ValueError): read_previous_note(database,task_id)


def test_legacy_new_task_does_not_use_its_own_same_instant_submission(database):
    pool(database,1,'code')
    batch=draw_daily_batch(database,local_today(),1,0,{},'fresh','')
    task_id=batch['task_ids'][0]
    task=database.execute('SELECT * FROM task WHERE id=?',(task_id,)).fetchone()
    now=datetime.fromisoformat(task['created_at'])
    start_attempt(database,task_id,'web',now)
    submit_code(database,Submission(task_id,'same-instant',now,'web',code_self_result='cannot_solve',note='own-note'))
    database.execute("DELETE FROM idempotency_record WHERE request_key='fresh'")
    assert daily_contexts(database,[task])[task_id]['kind']=='new'


def test_prior_note_api_and_pages_hide_body_on_get(monkeypatch):
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources', list)
    note='secret-prior-note <script>alert(1)</script>'
    with TestClient(app) as client:
        with closing(connect_database(app.state.database_path)) as db:
            old_question(db,note)
            batch=draw_daily_batch(db,local_today(),1,0,{},'new-plan','')
            db.commit()
        task=batch['task_ids'][0]
        for path in ('/',f'/practice/{task}','/review'):
            page=client.get(path)
            assert page.status_code==200
            assert note not in page.text
            if path.startswith('/practice/'):
                assert '复习题' in page.text and f'data-previous-note="{task}"' in page.text
            else:
                assert f'data-previous-note="{task}"' not in page.text
                assert '上次未填写备注' not in page.text
        with closing(connect_database(app.state.database_path)) as db:
            assert db.execute('SELECT COUNT(*) FROM question_exposure').fetchone()[0]==0
        path=f'/api/tasks/{task}/previous-note'
        assert client.get(path).status_code==405
        assert client.post(path).status_code==403
        response=client.post(path,headers={'X-Requested-With':'learning-practice'})
        assert response.status_code==200,response.text
        assert response.json()['note']==note
        assert 'answer_text' not in response.json()
        assert client.post(path,headers={'X-Requested-With':'learning-practice'}).json()['note']==note
        with closing(connect_database(app.state.database_path)) as db:
            assert db.execute('SELECT COUNT(*) FROM question_exposure').fetchone()[0]>=1


@pytest.mark.parametrize('note', ['prior hint',None])
def test_displayed_note_controls_independent_review_credit(database,note):
    old_question(database,note)
    batch=draw_daily_batch(database,local_today(),1,0,{},'new-plan','')
    task=batch['task_ids'][0]
    now=datetime.now(UTC)
    start_attempt(database,task,'web',now)
    read_previous_note(database,task)
    submit_code(database,Submission(task,'pass',datetime.now(UTC),'web',code_self_result='can_solve'))
    assert database.execute('SELECT COUNT(*) FROM valid_review_pass').fetchone()[0]==int(note is None)


def test_latest_empty_note_is_not_replaced_by_older_note_and_freezes(database, monkeypatch):
    old=old_question(database,'older-hint')
    first=draw_daily_batch(database,local_today(),1,0,{},'first','')
    task=first['task_ids'][0]
    now=datetime.now(UTC)-timedelta(seconds=1)
    start_attempt(database,task,'web',now)
    submit_code(database,Submission(task,'empty-latest',now,'web',code_self_result='cannot_solve'))
    later_time = now + timedelta(days=2)
    class LaterClock:
        @staticmethod
        def now(tz=None):
            return later_time.astimezone(tz)
    monkeypatch.setattr('app.plugins.today.tasks.datetime', LaterClock)
    monkeypatch.setattr('app.plugins.today.current_practice.datetime', LaterClock)
    second=draw_daily_batch(database,local_today(),1,0,{},'second','first')
    later=second['task_ids'][0]
    assert read_previous_note(database,later)['note'] is None
    assert read_previous_note(database,task)['note']=='older-hint'
    assert database.execute('SELECT note FROM attempt WHERE task_id=?',(old,)).fetchone()[0]=='older-hint'


def test_daily_context_and_notes_survive_full_backup_and_disabled_today(tmp_path,monkeypatch):
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources', list)
    with TestClient(app), closing(connect_database(app.state.database_path)) as db:
        old_question(db,'retained-prior-hint')
        batch=draw_daily_batch(db,local_today(),1,0,{},'new-plan','')
        db.commit()
        disable(db,'today')
        archive=export_learning_data(db,tmp_path/'daily.zip',app.state.database_path.parent/'media')
        before={name:[tuple(row) for row in db.execute(f'SELECT rowid,* FROM "{name}" ORDER BY rowid')]
            for name, in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
    restored=tmp_path/'restored'
    restore_backup(archive,restored)
    with closing(connect_database(restored/'learning.db')) as db:
        for name,rows in before.items():
            assert [tuple(row) for row in db.execute(f'SELECT rowid,* FROM "{name}" ORDER BY rowid')]==rows
    monkeypatch.setenv('LEARNING_DATA_DIR',str(restored))
    with TestClient(app) as client:
        task=batch['task_ids'][0]
        assert '可用模块' in client.get('/').text
        assert '复习题' in client.get(f'/practice/{task}').text
        result=client.post(f'/api/tasks/{task}/previous-note',headers={'X-Requested-With':'learning-practice'})
        assert result.status_code==200,result.text
        assert result.json()['note']=='retained-prior-hint'
