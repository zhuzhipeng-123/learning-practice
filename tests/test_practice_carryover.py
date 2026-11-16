from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.idempotency import IdempotencyConflictError
from app.domain import Submission
from app.learning.daily_context import daily_contexts
from app.learning.dashboard import activity_counts
from app.learning.learning_clock import local_today
from app.learning.practice import start_attempt, submit_code, submit_unable
from app.learning.practice_queue import pending_batches
from app.learning.review import enter_review
from app.learning.review_tasks import start_review_task
from app.learning.task_management import abandon_practice, recover_practice
from app.main import app
from app.plugins.free_practice.free_batches import batch_state, queue_batch, restore_free, run_batch
from app.plugins.today.current_practice import draw_daily_batch
from app.plugins.today.tasks import create_daily_plan
from app.storage.database import connect_database
from tests.learning_fixtures import pool
from tests.practice_fixtures import spec


def test_new_daily_batch_keeps_unfinished_work_and_excludes_its_questions(database):
    pool(database, 6, 'code')
    first = draw_daily_batch(database, local_today(), 2, 0, {}, 'carry-first', '')
    start_attempt(database, first['task_ids'][0], 'daily', datetime.now(UTC))
    questions = {row[0] for row in database.execute('SELECT question_id FROM task')}
    second = draw_daily_batch(database, local_today(), 2, 0, {}, 'carry-second', 'carry-first')
    assert [row[0] for row in database.execute(
        'SELECT status FROM task WHERE id IN (?,?) ORDER BY status', first['task_ids'],
    )] == ['in_progress', 'pending']
    assert not questions.intersection(row[0] for row in database.execute(
        'SELECT question_id FROM task WHERE id IN (?,?)', second['task_ids'],
    ))


def test_opening_a_new_day_does_not_retire_daily_or_free_tasks(monkeypatch):
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources', list)
    with TestClient(app) as client, connect_database(app.state.database_path) as db:
        pool(db, 2, 'code')
        yesterday = local_today() - timedelta(days=1)
        tasks = create_daily_plan(db, yesterday, 2, 0, {}, 'carry-yesterday')['tasks']
        db.execute("UPDATE task SET origin='free_practice' WHERE id=?", (tasks[1]['id'],))
        db.commit()
        before = [tuple(row) for row in db.execute('SELECT * FROM task ORDER BY id')]
        assert client.get('/').status_code == 200
        assert client.get('/free-practice').status_code == 200
        assert [tuple(row) for row in db.execute('SELECT * FROM task ORDER BY id')] == before


def test_next_day_free_restore_is_read_only_and_keeps_the_confirmed_batch(database, monkeypatch):
    monkeypatch.setattr('app.plugins.free_practice.free_batches.schedule_batch', lambda *a, **kw: None)
    pool(database, 5, 'code')
    database.commit()
    batch = queue_batch(database, {**spec(), 'question_source': 'original', 'count': 2}, 'carry-free')
    run_batch(Path(database.execute('PRAGMA database_list').fetchone()[2]), batch['id'])
    assert batch_state(database, batch['id'])['status'] == 'complete'
    tomorrow = local_today() + timedelta(days=1)
    monkeypatch.setattr('app.plugins.free_practice.free_batches.local_today', lambda: tomorrow)
    before = database.total_changes
    state = restore_free(database)
    assert state['code']['batch']['id'] == batch['id']
    assert state['code']['result_batch']['id'] == batch['id']
    assert database.total_changes == before


@pytest.mark.parametrize('kind', ['code', 'theory'])
@pytest.mark.parametrize('started', [False, True])
def test_abandonment_keeps_an_unsubmitted_question_new(database, kind, started):
    pool(database, 1, kind)
    batch = draw_daily_batch(database, local_today(), int(kind == 'code'), int(kind == 'theory'), {}, 'new-question', '', old_percent=0)
    task_id = batch['task_ids'][0]
    if started:
        attempt_id = start_attempt(database, task_id, 'web', datetime.now(UTC))
        database.execute('UPDATE attempt SET note=? WHERE id=?', ('Unsubmitted personal draft', attempt_id))
        database.commit()
    before = [tuple(row) for row in database.execute('SELECT * FROM attempt')]
    payload = [{'id': task_id, 'status': 'in_progress' if started else 'pending'}]
    abandoned = abandon_practice(database, payload, 'abandon-new')
    assert abandon_practice(database, payload, 'abandon-new') == abandoned
    assert [tuple(row) for row in database.execute('SELECT * FROM attempt')] == before
    for table in ('mastery_assessment', 'review_round', 'valid_review_pass', 'question_exposure'):
        assert database.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0] == 0
    assert database.execute('SELECT first_submitted_at FROM question').fetchone()[0] is None
    again = draw_daily_batch(database, local_today(), int(kind == 'code'), int(kind == 'theory'), {}, 'new-again', 'new-question', old_percent=0)
    assert again['daily_contexts'][again['task_ids'][0]]['kind'] == 'new'
    assert database.execute('SELECT COUNT(DISTINCT question_id) FROM task').fetchone()[0] == 1
    assert batch['daily_contexts'][task_id]['kind'] == 'new'


def test_abandoning_a_previously_practiced_question_preserves_its_history(database, monkeypatch):
    pool(database, 1, 'code')
    first = draw_daily_batch(database, local_today(), 1, 0, {}, 'old-prior', '')
    task_id = first['task_ids'][0]
    now = datetime.now(UTC)
    start_attempt(database, task_id, 'web', now)
    submit_code(database, Submission(task_id, 'old-submission', now, 'web', code_self_result='can_solve', note='Saved note'))
    class DueClock:
        @staticmethod
        def now(tz=None):
            return (now + timedelta(days=2)).astimezone(tz)
    monkeypatch.setattr('app.plugins.today.tasks.datetime', DueClock)
    second = draw_daily_batch(database, local_today(), 1, 0, {}, 'old-pending', 'old-prior', old_percent=100)
    before = [tuple(row) for row in database.execute('SELECT * FROM attempt')]
    first_submitted = database.execute('SELECT first_submitted_at FROM question').fetchone()[0]
    abandon_practice(database, [{'id': second['task_ids'][0], 'status': 'pending'}], 'abandon-old')
    third = draw_daily_batch(database, local_today(), 1, 0, {}, 'old-again', 'old-pending', old_percent=100)
    assert third['daily_contexts'][third['task_ids'][0]]['kind'] == 'old'
    assert [tuple(row) for row in database.execute('SELECT * FROM attempt')] == before
    assert database.execute('SELECT first_submitted_at FROM question').fetchone()[0] == first_submitted


def test_abandonment_checks_the_whole_observed_selection_before_writing(database):
    pool(database, 2, 'code')
    batch = draw_daily_batch(database, local_today(), 2, 0, {}, 'atomic-batch', '')
    selections = [{'id': task_id, 'status': 'pending'} for task_id in batch['task_ids']]
    start_attempt(database, selections[1]['id'], 'web', datetime.now(UTC))
    before = [tuple(row) for row in database.execute('SELECT * FROM task ORDER BY id')]
    with pytest.raises(IdempotencyConflictError, match='状态已变化'):
        abandon_practice(database, selections, 'stale-abandon')
    assert [tuple(row) for row in database.execute('SELECT * FROM task ORDER BY id')] == before
    assert database.execute("SELECT COUNT(*) FROM idempotency_record WHERE request_key='stale-abandon'").fetchone()[0] == 0


def test_carryover_submission_counts_on_the_actual_day_and_keeps_frozen_context(database, monkeypatch):
    yesterday = local_today() - timedelta(days=1)
    pool(database, 1, 'code')
    with monkeypatch.context() as clock:
        clock.setattr('app.plugins.today.current_practice.local_today', lambda: yesterday)
        batch = draw_daily_batch(database, yesterday, 1, 0, {}, 'yesterday-confirmed', '', old_percent=0)
    task_id = batch['task_ids'][0]
    start_attempt(database, task_id, 'web', datetime.now(UTC) - timedelta(days=1))
    submit_code(database, Submission(task_id, 'today-completion', datetime.now(UTC), 'web', code_self_result='can_solve'))
    counts = activity_counts(database, yesterday, local_today(), 'daily')
    assert yesterday.isoformat() not in counts
    assert counts[local_today().isoformat()]['total'] == 1
    task = database.execute('SELECT * FROM task WHERE id=?', (task_id,)).fetchone()
    assert task['status'] == 'completed' and task['plan_id'] == batch['plan_id']
    assert daily_contexts(database, [task])[task_id]['kind'] == 'new'


def test_review_entry_reuses_carried_task_without_creating_another(database):
    pool(database, 1, 'code')
    yesterday = local_today() - timedelta(days=1)
    task = create_daily_plan(database, yesterday, 1, 0, {}, 'review-carried')['tasks'][0]
    row = database.execute('SELECT q.id,v.review_basis_id FROM question q JOIN question_version v ON v.id=q.current_version_id').fetchone()
    enter_review(database, row['id'], row['review_basis_id'], 'user', datetime.now(UTC))
    result = start_review_task(database, row['id'], local_today(), 'continue-review-carried')
    assert result == {'task_id': task['id'], 'created': False}
    assert database.execute('SELECT COUNT(*) FROM task').fetchone()[0] == 1


def test_archive_recovery_is_explicit_preserves_drafts_and_rejects_duplicate_work(database):
    pool(database, 1, 'theory')
    batch = draw_daily_batch(database, local_today(), 0, 1, {}, 'recover-original', '')
    task_id = batch['task_ids'][0]
    attempt = start_attempt(database, task_id, 'web', datetime.now(UTC))
    database.execute('UPDATE attempt SET answer_text=?,note=? WHERE id=?', ('Unsubmitted text', 'Unsubmitted note', attempt))
    database.commit()
    abandon_practice(database, [{'id': task_id, 'status': 'in_progress'}], 'recover-abandon')
    task = dict(database.execute('SELECT * FROM task WHERE id=?', (task_id,)).fetchone())
    before = [tuple(row) for row in database.execute('SELECT * FROM attempt')]
    assert pending_batches(database) == []
    result = recover_practice(database, task_id, task['cancelled_at'], 'explicit-recover')
    assert recover_practice(database, task_id, task['cancelled_at'], 'explicit-recover') == result
    assert result['status'] == 'in_progress'
    assert [tuple(row) for row in database.execute('SELECT * FROM attempt')] == before
    assert database.execute('SELECT question_version_id,cancelled_at FROM task WHERE id=?', (task_id,)).fetchone()[:] == (task['question_version_id'], task['cancelled_at'])
    assert pending_batches(database)[0]['tasks'][0]['id'] == task_id
    with pytest.raises(IdempotencyConflictError, match='状态已变化'):
        abandon_practice(database, [{'id': task_id, 'status': 'in_progress'}], 'stale-before-recovery')
    abandon_practice(database, [{'id': task_id, 'status': 'in_progress', 'cancelled_at': task['cancelled_at']}], 'abandon-recovered')
    latest = database.execute('SELECT cancelled_at FROM task WHERE id=?', (task_id,)).fetchone()[0]
    newer = draw_daily_batch(database, local_today(), 0, 1, {}, 'another-pending', 'recover-original')
    with pytest.raises(ValueError, match='已有待练'):
        recover_practice(database, task_id, latest, 'duplicate-recover')
    assert database.execute('SELECT status FROM task WHERE id=?', (newer['task_ids'][0],)).fetchone()[0] == 'pending'


def test_completed_work_cannot_be_abandoned_or_recovered(database):
    pool(database, 1, 'theory')
    task_id = draw_daily_batch(database, local_today(), 0, 1, {}, 'completed-task', '')['task_ids'][0]
    now = datetime.now(UTC)
    start_attempt(database, task_id, 'web', now)
    submit_unable(database, Submission(task_id, 'unable-completed', now, 'web', mastery_level='unknown'))
    before = [tuple(row) for row in database.execute('SELECT * FROM attempt')]
    with pytest.raises(IdempotencyConflictError):
        abandon_practice(database, [{'id': task_id, 'status': 'in_progress'}], 'cannot-abandon')
    # Historical retired interviews can have later submitted evidence: do not replay their work.
    database.execute("UPDATE task SET status='cancelled' WHERE id=?", (task_id,))
    database.commit()
    with pytest.raises(ValueError, match='已有提交'):
        recover_practice(database, task_id, None, 'cannot-recover')
    assert [tuple(row) for row in database.execute('SELECT * FROM attempt')] == before


def test_legacy_cancel_cannot_remove_a_later_recovered_task(database):
    from app.learning.task_management import cancel_unstarted_task

    pool(database, 1, 'code')
    task_id = draw_daily_batch(database, local_today(), 1, 0, {}, 'legacy-cancel-task', '')['task_ids'][0]
    assert cancel_unstarted_task(database, task_id)['status'] == 'cancelled'
    stamp = database.execute('SELECT cancelled_at FROM task WHERE id=?', (task_id,)).fetchone()[0]
    recover_practice(database, task_id, stamp, 'legacy-explicit-recover')
    with pytest.raises(ValueError, match='已经找回'):
        cancel_unstarted_task(database, task_id)
    assert database.execute('SELECT status FROM task WHERE id=?', (task_id,)).fetchone()[0] == 'pending'


def test_archive_and_abandon_replay_over_http_do_not_expose_answers_or_change_newer_work(monkeypatch):
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources', list)
    with TestClient(app) as client, connect_database(app.state.database_path) as db:
        pool(db, 3, 'code')
        batch = draw_daily_batch(db, local_today(), 1, 0, {}, 'api-abandon-first', '')
        task_id = batch['task_ids'][0]
        attempt = start_attempt(db, task_id, 'web', datetime.now(UTC))
        db.execute('UPDATE attempt SET answer_text=? WHERE id=?', ('Private unsubmitted text', attempt))
        db.commit()
        body = {'tasks': [{'id': task_id, 'status': 'in_progress'}]}
        headers = {'X-Requested-With': 'learning-practice', 'Idempotency-Key': 'abandon-response-lost'}
        first = client.post('/api/practice/abandon', json=body, headers=headers)
        assert first.status_code == 200
        archive = client.get('/practice/archive', follow_redirects=False)
        assert archive.status_code == 303 and archive.headers['location'] == '/'
        for page in ('/', '/free-practice'):
            html = client.get(page).text
            assert f'data-task-id="{task_id}"' not in html and '/practice/archive' not in html
            assert 'Private unsubmitted text' not in html
        assert db.execute('SELECT answer_text FROM attempt WHERE id=?', (attempt,)).fetchone()[0] == 'Private unsubmitted text'
        newer = draw_daily_batch(db, local_today(), 1, 0, {}, 'api-abandon-next', 'api-abandon-first')
        assert client.post('/api/practice/abandon', json=body, headers=headers).json() == first.json()
        conflict = client.post('/api/practice/abandon', json={'tasks': [{'id': newer['task_ids'][0], 'status': 'pending'}]}, headers=headers)
        assert conflict.status_code == 409
        assert db.execute('SELECT status FROM task WHERE id=?', (newer['task_ids'][0],)).fetchone()[0] == 'pending'
        assert db.execute('SELECT COUNT(*) FROM question_exposure').fetchone()[0] == 0
        assert db.execute('SELECT COUNT(*) FROM model_job').fetchone()[0] == 0


def test_pending_projection_is_query_only_and_hides_unpublished_free_results(database, monkeypatch):
    from app.plugins.free_practice.free_requests import execute_free_request
    monkeypatch.setattr('app.plugins.free_practice.free_batches.schedule_batch', lambda *a, **kw: None)
    pool(database, 3, 'code')
    database.commit()
    batch = queue_batch(database, {**spec(), 'question_source': 'original'}, 'unpublished-free')
    plan = database.execute('SELECT plan_id FROM free_practice_batch WHERE id=?', (batch['id'],)).fetchone()[0]
    execute_free_request(database, {**spec(), 'question_source': 'original', 'plan_id': plan}, 'free-batch:' + batch['id'])
    before = database.total_changes
    database.execute('PRAGMA query_only=ON')
    try:
        assert pending_batches(database) == []
        assert database.total_changes == before
    finally:
        database.execute('PRAGMA query_only=OFF')
    run_batch(Path(database.execute('PRAGMA database_list').fetchone()[2]), batch['id'])
    assert pending_batches(database)[0]['tasks'][0]['id'] == batch_state(database, batch['id'])['result']['task_ids'][0]


def test_abandonment_and_recovery_receipts_survive_a_complete_backup(database, tmp_path):
    import sqlite3

    from app.core.exports import export_learning_data
    from scripts.restore_backup import restore_backup

    pool(database, 2, 'code')
    batch = draw_daily_batch(database, local_today(), 2, 0, {}, 'backup-batch', '')
    restored_task, abandoned_task = batch['task_ids']
    abandon_practice(database, [{'id': restored_task, 'status': 'pending'},
                               {'id': abandoned_task, 'status': 'pending'}], 'backup-abandon')
    cancelled_at = database.execute('SELECT cancelled_at FROM task WHERE id=?', (restored_task,)).fetchone()[0]
    recover_practice(database, restored_task, cancelled_at, 'backup-recover')
    database.commit()
    tables = [row[0] for row in database.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
    before = {table: [tuple(row) for row in database.execute(f'SELECT rowid,* FROM "{table}" ORDER BY rowid')]
              for table in tables}
    archive = export_learning_data(database, tmp_path/'carryover.zip', tmp_path/'media')
    destination = tmp_path/'restored-carryover'
    restore_backup(archive, destination)
    with sqlite3.connect(destination/'learning.db') as restored:
        after = {table: [tuple(row) for row in restored.execute(f'SELECT rowid,* FROM "{table}" ORDER BY rowid')]
                 for table in tables}
    assert len(tables) == 70 and before == after


def test_archive_and_explicit_queue_commands_remain_available_without_entry_plugins(tmp_path, monkeypatch):
    from app.storage.database import initialize_database
    from tests.helpers import disable

    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources', list)
    data = tmp_path/'app-data'
    data.mkdir()
    with connect_database(data/'learning.db') as db:
        initialize_database(db)
        pool(db, 1, 'code')
        task_id = create_daily_plan(db, local_today(), 1, 0, {}, 'before-modules-off')['tasks'][0]['id']
        for plugin in ('today', 'free_practice'):
            disable(db, plugin)
    with TestClient(app) as client:
        headers = {'X-Requested-With':'learning-practice', 'Idempotency-Key':'resident-abandon'}
        response = client.post('/api/practice/abandon', json={'tasks':[{'id':task_id,'status':'pending'}]}, headers=headers)
        assert response.status_code == 200
        assert client.get('/practice/archive').status_code == 200
        with connect_database(data/'learning.db') as db:
            cancelled_at = db.execute('SELECT cancelled_at FROM task WHERE id=?', (task_id,)).fetchone()[0]
        recovered = client.post('/api/practice/recover', json={'id':task_id,'cancelled_at':cancelled_at},
            headers={**headers, 'Idempotency-Key':'resident-recover'})
        assert recovered.status_code == 200
        assert client.get(f'/practice/{task_id}').status_code == 200
