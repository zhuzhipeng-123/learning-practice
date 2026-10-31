import re
from datetime import UTC, date, datetime, timedelta
from html import unescape
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from app.core.idempotency import IdempotencyConflictError
from app.domain import Submission
from app.learning.interview import InterviewError, add_turn, start_session
from app.learning.interview_assessment import assess_code
from app.learning.learning_clock import local_today
from app.learning.lifecycle import retire_tasks
from app.learning.practice import start_attempt, submit_code
from app.learning.review import enter_review
from app.main import app
from app.plugins.free_practice.free_batches import (
    batch_state,
    practice_state,
    queue_batch,
    retry_batch,
    run_batch,
)
from app.plugins.today.current_practice import (
    adopt_legacy_daily_batch,
    current_daily_batch,
    draw_daily_batch,
)
from app.plugins.today.tasks import create_daily_plan
from app.storage.database import connect_database
from tests.test_free_batches import spec
from tests.test_student_workflow import pool


def test_today_completion_feedback_is_uncached_and_keeps_frozen_new_label(monkeypatch):
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources', list)
    with TestClient(app) as client, connect_database(app.state.database_path) as db:
        pool(db, 2, 'code')
        db.commit()
        batch = draw_daily_batch(db, local_today(), 2, 0, {}, 'completion-feedback', '', old_percent=0)
        task_id = batch['task_ids'][0]
        now = datetime.now(UTC)
        start_attempt(db, task_id, 'web', now)
        submit_code(db, Submission(task_id, 'completion-feedback-submit', now, 'web', code_self_result='can_solve'))
        before = [tuple(row) for row in db.execute('SELECT rowid,* FROM task ORDER BY rowid')]
        page = client.get('/')
        assert page.headers.get('cache-control') == 'no-store'
        assert '✓ 本次已完成 1 / 2 题' in page.text
        completed = re.search(r'data-task-id="' + task_id + r'"[^>]*>(.*?)</div><a', page.text, re.DOTALL)
        assert completed and '✓ 本次已完成' in completed[1] and '新题' in completed[1]
        assert '本次已完成不代表答对或完成复习' in page.text
        assert [tuple(row) for row in db.execute('SELECT rowid,* FROM task ORDER BY rowid')] == before
        assert current_daily_batch(db, batch['plan_id']) == batch


def test_daily_new_batch_preserves_started_work_submissions_and_review(database):
    pool(database, 8, 'code')
    first = draw_daily_batch(database, local_today(), 3, 0, {}, 'first', '')
    done, started, unused = first['task_ids']
    now = datetime.now(UTC)
    start_attempt(database, done, 'daily', now)
    submit_code(database, Submission(done, 'answer', now, 'daily', code_self_result='cannot_solve'))
    start_attempt(database, started, 'daily', now)
    session = start_session(database, unused, now)
    reviews = [tuple(r) for r in database.execute('SELECT * FROM review_round')]
    second = draw_daily_batch(database, local_today(), 2, 0, {}, 'second', 'first')
    assert set(first['task_ids']).isdisjoint(second['task_ids'])
    assert [database.execute('SELECT status FROM task WHERE id=?', (t,)).fetchone()[0]
            for t in first['task_ids']] == ['completed', 'in_progress', 'pending']
    assert database.execute('SELECT status FROM interview_session WHERE id=?', (session,)).fetchone()[0] == 'active'
    assert [tuple(r) for r in database.execute('SELECT * FROM review_round')] == reviews
    assert database.execute('SELECT COUNT(*) FROM attempt WHERE submitted_at IS NOT NULL').fetchone()[0] == 1
    submit_code(database, Submission(started, 'continued-answer', now, 'daily', code_self_result='can_solve'))
    assert draw_daily_batch(database, local_today(), 3, 0, {}, 'first', '') == first
    assert current_daily_batch(database, first['plan_id']) == second
    with pytest.raises(IdempotencyConflictError):
        draw_daily_batch(database, local_today(), 2, 0, {}, 'stale-tab', 'first')
    assert current_daily_batch(database, first['plan_id']) == second


def test_invalid_new_daily_batch_rolls_back_retirement(database):
    pool(database, 3, 'code')
    first = draw_daily_batch(database, local_today(), 1, 0, {}, 'first', '')
    with pytest.raises(ValueError):
        draw_daily_batch(database, local_today(), 1, 0, {'invalid': 1}, 'invalid', 'first')
    assert database.execute('SELECT status FROM task WHERE id=?', (first['task_ids'][0],)).fetchone()[0] == 'pending'
    assert current_daily_batch(database, first['plan_id']) == first


def test_empty_replacement_pool_keeps_the_confirmed_batch(database):
    pool(database, 1, 'code')
    first = draw_daily_batch(database, local_today(), 1, 0, {}, 'first', '')
    database.execute("UPDATE question SET source_status='removed' WHERE id=(SELECT question_id FROM task WHERE id=?)",
                     (first['task_ids'][0],))
    database.commit()
    with pytest.raises(ValueError, match='原题单已保留'):
        draw_daily_batch(database, local_today(), 1, 0, {}, 'empty', 'first')
    assert database.execute('SELECT status FROM task WHERE id=?', (first['task_ids'][0],)).fetchone()[0] == 'pending'
    assert current_daily_batch(database, first['plan_id']) == first


def test_legacy_automatic_batch_is_not_treated_as_confirmation(database):
    pool(database, 2, 'code')
    legacy = draw_daily_batch(
        database, local_today(), 1, 0, {}, 'daily-auto:' + local_today().isoformat(), ''
    )
    assert current_daily_batch(database, legacy['plan_id']) is None
    confirmed = draw_daily_batch(database, local_today(), 1, 0, {}, 'confirmed', '')
    assert current_daily_batch(database, confirmed['plan_id']) == confirmed


def test_adopt_legacy_batch_replays_without_changing_tasks_or_progress(database):
    pool(database, 2, 'code')
    legacy = draw_daily_batch(
        database, local_today(), 2, 0, {}, 'daily-auto:' + local_today().isoformat(), ''
    )
    started = legacy['task_ids'][0]
    start_attempt(database, started, 'daily', datetime.now(UTC))
    before = [tuple(row) for row in database.execute(
        'SELECT id,status,question_version_id FROM task WHERE plan_id=? ORDER BY id',
        (legacy['plan_id'],),
    )]

    adopted = adopt_legacy_daily_batch(database, local_today(), 'adopt-legacy', legacy['batch_key'])
    assert adopt_legacy_daily_batch(database, local_today(), 'adopt-legacy', legacy['batch_key']) == adopted
    assert adopted['task_ids'] == legacy['task_ids']
    assert [tuple(row) for row in database.execute(
        'SELECT id,status,question_version_id FROM task WHERE plan_id=? ORDER BY id',
        (legacy['plan_id'],),
    )] == before
    assert database.execute('SELECT COUNT(*) FROM attempt WHERE task_id=?', (started,)).fetchone()[0] == 1
    with pytest.raises(IdempotencyConflictError):
        adopt_legacy_daily_batch(database, local_today(), 'adopt-legacy', 'different-legacy-batch')


def test_adopt_legacy_batch_api_is_replayable_and_rejects_changed_payload(monkeypatch):
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources', list)
    with TestClient(app) as client:
        db = connect_database(app.state.database_path)
        pool(db, 1, 'code')
        db.commit()
        legacy = draw_daily_batch(
            db, local_today(), 1, 0, {}, 'daily-auto:' + local_today().isoformat(), ''
        )
        task_id = legacy['task_ids'][0]
        start_attempt(db, task_id, 'daily', datetime.now(UTC))
        body = {
            'plan_date': local_today().isoformat(),
            'code_target': 1,
            'theory_target': 0,
            'adopt_legacy': True,
            'expected_batch': legacy['batch_key'],
        }
        headers = {'X-Requested-With': 'learning-practice', 'Idempotency-Key': 'adopt-api'}
        path = '/api/plans/' + legacy['plan_id']

        first = client.put(path, headers=headers, json=body)
        replay = client.put(path, headers=headers, json=body)
        conflict = client.put(
            path,
            headers=headers,
            json={**body, 'expected_batch': 'different-legacy-batch'},
        )

        assert first.status_code == 200 and replay.json() == first.json()
        assert first.json()['task_ids'] == legacy['task_ids']
        assert conflict.status_code == 409
        assert db.execute('SELECT status FROM task WHERE id=?', (task_id,)).fetchone()[0] == 'in_progress'
        assert db.execute('SELECT COUNT(*) FROM attempt WHERE task_id=?', (task_id,)).fetchone()[0] == 1
        db.close()


def test_rollover_keeps_daily_free_and_review_work(database):
    pool(database, 5, 'code')
    yesterday = local_today() - timedelta(days=1)
    plan = create_daily_plan(database, yesterday, 3, 0, {}, 'yesterday')
    tasks = plan['tasks']
    database.execute("UPDATE task SET origin='free_practice' WHERE id=?", (tasks[1]['id'],))
    database.execute("UPDATE task SET origin='review',target_kind='added' WHERE id=?", (tasks[2]['id'],))
    basis = database.execute('SELECT review_basis_id FROM question_version WHERE id=?', (tasks[2]['question_version_id'],)).fetchone()[0]
    enter_review(database, tasks[2]['question_id'], basis, 'user', datetime.now(UTC))
    database.commit()
    before = [tuple(r) for r in database.execute('SELECT * FROM review_round')]
    assert [database.execute('SELECT status FROM task WHERE id=?', (t['id'],)).fetchone()[0]
            for t in tasks] == ['pending', 'pending', 'pending']
    assert [tuple(r) for r in database.execute('SELECT * FROM review_round')] == before


@pytest.mark.parametrize('origin', ['daily', 'free_practice'])
def test_historically_retired_task_keeps_its_already_open_interview(database, origin):
    pool(database, 1, 'theory')
    yesterday = local_today() - timedelta(days=1)
    task = create_daily_plan(database, yesterday, 0, 1, {}, 'interview-yesterday')['tasks'][0]
    database.execute('UPDATE task SET origin=? WHERE id=?', (origin, task['id']))
    session = start_session(database, task['id'], datetime.now(UTC) - timedelta(days=1))

    retire_tasks(database, [task['id']], end_interviews=False)
    assert database.execute('SELECT status FROM task WHERE id=?', (task['id'],)).fetchone()[0] == 'cancelled'
    assert database.execute('SELECT status FROM interview_session WHERE id=?', (session,)).fetchone()[0] == 'active'

    add_turn(database, session, 'user', 'My saved interview answer', datetime.now(UTC))
    assert database.execute('SELECT status FROM task WHERE id=?', (task['id'],)).fetchone()[0] == 'cancelled'
    assert database.execute('SELECT COUNT(*) FROM interview_turn WHERE session_id=?', (session,)).fetchone()[0] == 1


@pytest.mark.parametrize('days_ago,expected_added', [(1, 0), (0, 1)])
def test_free_new_batch_keeps_existing_interview_and_avoids_pending_question(database, monkeypatch, days_ago, expected_added):
    monkeypatch.setattr('app.plugins.free_practice.free_batches.schedule_batch', lambda *args, **kwargs: None)
    pool(database, 1 if days_ago else 3, 'theory')
    old_day = local_today() - timedelta(days=days_ago)
    old_task = create_daily_plan(database, old_day, 0, 1, {}, 'old-free-interview')['tasks'][0]
    database.execute("UPDATE task SET origin='free_practice' WHERE id=?", (old_task['id'],))
    session = start_session(database, old_task['id'], datetime.now(UTC) - timedelta(days=days_ago))
    database.commit()

    new_batch = queue_batch(database, {**spec('theory'), 'question_source': 'original'}, 'new-day-free')
    location = Path(database.execute('PRAGMA database_list').fetchone()[2])
    run_batch(location, new_batch['id'])

    state = batch_state(database, new_batch['id'])
    assert state['status'] == 'complete'
    assert state['result']['added'] == expected_added
    assert database.execute('SELECT status FROM task WHERE id=?', (old_task['id'],)).fetchone()[0] == 'pending'
    assert database.execute('SELECT status FROM interview_session WHERE id=?', (session,)).fetchone()[0] == 'active'
    add_turn(database, session, 'user', 'Answer after confirming a new free batch', datetime.now(UTC))


@pytest.mark.parametrize('kind', ['theory', 'code'])
def test_interview_page_preserves_historically_retired_task(monkeypatch, kind):
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources', list)
    with TestClient(app) as client:
        with connect_database(app.state.database_path) as database:
            pool(database, 1, kind)
            yesterday = local_today() - timedelta(days=1)
            task = create_daily_plan(database, yesterday, int(kind == 'code'), int(kind == 'theory'), {}, 'api-interview-yesterday')['tasks'][0]
            session = start_session(database, task['id'], datetime.now(UTC) - timedelta(days=1))
            retire_tasks(database, [task['id']], end_interviews=False)
        conversation = client.get(f'/api/interviews/{session}/conversation')
        assert conversation.status_code == 200
        assert conversation.json()['status'] == 'active'
        saved = client.post(f'/api/interviews/{session}/turns', json={
            'role': 'user', 'content': 'Answer after midnight', 'created_at': datetime.now(UTC).isoformat(),
            'expected_revision': conversation.json()['revision'],
        }, headers={'X-Requested-With': 'learning-practice', 'Idempotency-Key': 'rollover-answer'})
        assert saved.status_code == 200
        if kind == 'code':
            assessed = client.post(f'/api/interviews/{session}/code-assessment', json={
                'result': 'can_solve', 'note': 'Worked through the example',
            }, headers={'X-Requested-With': 'learning-practice', 'Idempotency-Key': 'rollover-code-assessment'})
            assert assessed.status_code == 200
            history = client.get(f"/questions/{task['question_id']}/history")
            assert '面试 · 会做' in history.text
            practice = client.get(f"/practice/{task['id']}")
            assert 'id="show-saved"' in practice.text
            assert '面试练习 · 已从计划移出' in practice.text
            assert f'href="/interview/{session}"' in practice.text
        with connect_database(app.state.database_path) as database:
            assert database.execute('SELECT status FROM task WHERE id=?', (task['id'],)).fetchone()[0] == 'cancelled'


def test_historical_code_interview_assessment_keeps_task_retired(database):
    pool(database, 1, 'code')
    yesterday = local_today() - timedelta(days=1)
    task = create_daily_plan(database, yesterday, 1, 0, {}, 'code-interview-yesterday')['tasks'][0]
    session = start_session(database, task['id'], datetime.now(UTC) - timedelta(days=1))
    retire_tasks(database, [task['id']], end_interviews=False)
    add_turn(database, session, 'user', 'Here is my explanation', datetime.now(UTC))

    result = assess_code(database, session, 'can_solve', 'Worked through the example', 'code-after-midnight')
    assert database.execute('SELECT status FROM task WHERE id=?', (task['id'],)).fetchone()[0] == 'cancelled'
    assert database.execute('SELECT submitted_at FROM attempt WHERE id=?', (result['attempt_id'],)).fetchone()[0]


@pytest.mark.parametrize('origin', ['daily', 'free_practice'])
@pytest.mark.parametrize('kind', ['theory', 'code'])
def test_historically_retired_interview_preserves_practice_draft(monkeypatch, origin, kind):
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources', list)
    day = date(2026, 10, 18)
    now = datetime(2026, 10, 18, 15, 59, tzinfo=UTC)
    monkeypatch.setattr('app.learning.learning_clock.local_now', lambda: now.astimezone(ZoneInfo('Asia/Shanghai')))
    with TestClient(app) as client:
        with connect_database(app.state.database_path) as db:
            pool(db, 1, kind)
            task = create_daily_plan(db, day, int(kind == 'code'), int(kind == 'theory'), {},
                                     'draft-before-midnight')['tasks'][0]
            db.execute('UPDATE task SET origin=? WHERE id=?', (origin, task['id']))
            session = start_session(db, task['id'], now)
            attempt = start_attempt(db, task['id'], origin, now)
            db.execute('UPDATE attempt SET answer_text=?,note=? WHERE id=?',
                       ('  Unsubmitted draft\n逐字保留  ', 'Original practice note', attempt))
            before = dict(db.execute('SELECT * FROM attempt WHERE id=?', (attempt,)).fetchone())
            retire_tasks(db, [task['id']], end_interviews=False)

        now += timedelta(minutes=2)  # Shanghai midnight, while UTC is still October 18.
        conversation = client.get(f'/api/interviews/{session}/conversation')
        assert conversation.status_code == 200
        headers = {'X-Requested-With': 'learning-practice', 'Idempotency-Key': 'retired-answer'}
        body = {'role': 'user', 'content': 'Interview answer after midnight',
                'created_at': now.isoformat(), 'expected_revision': conversation.json()['revision']}
        saved = client.post(f'/api/interviews/{session}/turns', json=body, headers=headers)
        assert saved.status_code == 200, saved.text
        assert client.post(f'/api/interviews/{session}/turns', json=body, headers=headers).json() == saved.json()
        changed = client.post(f'/api/interviews/{session}/turns',
                              json={**body, 'content': 'Changed answer'}, headers=headers)
        assert changed.status_code == 409
        stale = client.post(f'/api/interviews/{session}/turns', json=body,
                            headers={**headers, 'Idempotency-Key': 'stale-retired-answer'})
        assert stale.status_code == 409 and '对话已更新' in stale.text
        if kind == 'code':
            assessment_headers = {**headers, 'Idempotency-Key': 'retired-assessment'}
            assessment_body = {'result': 'cannot_solve', 'note': 'Interview self-assessment'}
            assessed = client.post(f'/api/interviews/{session}/code-assessment',
                                   json=assessment_body, headers=assessment_headers)
            assert assessed.status_code == 200, assessed.text
            assert assessed.json()['attempt_id'] != attempt
            assert client.post(f'/api/interviews/{session}/code-assessment',
                               json=assessment_body, headers=assessment_headers).json() == assessed.json()
        with connect_database(app.state.database_path) as db:
            assert dict(db.execute('SELECT * FROM attempt WHERE id=?', (attempt,)).fetchone()) == before
            if kind == 'code':
                recorded = db.execute('SELECT entry_mode,code_self_result,note,submitted_at '
                                      'FROM attempt WHERE id=?', (assessed.json()['attempt_id'],)).fetchone()
                assert recorded[:3] == ('interview', 'cannot_solve', 'Interview self-assessment')
                assert recorded['submitted_at']
            assert db.execute('SELECT status,completed_at FROM task WHERE id=?',
                              (task['id'],)).fetchone()[:] == ('cancelled', None)
            assert db.execute('SELECT COUNT(*) FROM task').fetchone()[0] == 1
            assert db.execute('SELECT COUNT(*) FROM daily_plan').fetchone()[0] == 1
            assert db.execute('SELECT COUNT(*) FROM interview_turn WHERE session_id=?', (session,)).fetchone()[0] == 1
            assert db.execute('SELECT COUNT(*) FROM valid_review_pass').fetchone()[0] == 0
            assert db.execute('SELECT COUNT(*) FROM model_job').fetchone()[0] == 0


@pytest.mark.parametrize('origin', ['daily', 'free_practice'])
def test_explicit_abandonment_ended_interview_stays_closed_with_draft(database, origin):
    from app.learning.task_management import abandon_practice

    pool(database, 3, 'theory')
    batch = draw_daily_batch(database, local_today(), 0, 1, {}, 'before-replacement', '')
    task_id = batch['task_ids'][0]
    database.execute('UPDATE task SET origin=? WHERE id=?', (origin, task_id))
    session = start_session(database, task_id, datetime.now(UTC))
    attempt = start_attempt(database, task_id, origin, datetime.now(UTC))
    before = dict(database.execute('SELECT * FROM attempt WHERE id=?', (attempt,)).fetchone())
    abandon_practice(database, [{'id': task_id, 'status': 'in_progress'}], 'abandon-open-interview')
    with pytest.raises(InterviewError, match='not active'):
        add_turn(database, session, 'user', 'Must not reopen', datetime.now(UTC), 'ended-answer')
    assert database.execute('SELECT status FROM interview_session WHERE id=?', (session,)).fetchone()[0] == 'ended'
    assert database.execute('SELECT COUNT(*) FROM interview_turn').fetchone()[0] == 0
    assert dict(database.execute('SELECT * FROM attempt WHERE id=?', (attempt,)).fetchone()) == before


def test_new_daily_api_progress_and_stale_page_are_current_batch_only(monkeypatch):
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources', list)
    with TestClient(app) as client:
        db = connect_database(app.state.database_path)
        pool(db, 5, 'code')
        db.commit()
        headers = {'X-Requested-With': 'learning-practice', 'Idempotency-Key': 'first'}
        body = {'plan_date': local_today().isoformat(), 'code_target': 2, 'theory_target': 0,
                'fresh_batch': True, 'expected_batch': ''}
        first = client.post('/api/plans', headers=headers, json=body).json()
        path = '/api/plans/' + first['plan_id']
        second = client.put(path, headers={**headers, 'Idempotency-Key': 'second'}, json={**body, 'expected_batch': 'first'}).json()
        assert second['batch_key'] == 'second'
        stale = client.put(path, headers={**headers, 'Idempotency-Key': 'stale'}, json={**body, 'expected_batch': 'first'})
        assert stale.status_code == 409 and '其他页面更新' in stale.text
        assert client.post('/api/plans', headers=headers, json=body).json() == first
        assert all(t in client.get('/').text for t in second['task_ids'])
        html = client.get('/?batch=second').text
        assert all(t in html for t in second['task_ids'])
        assert all(t in html for t in first['task_ids'])
        assert all(t not in client.get('/history').text for t in first['task_ids'])
        result = client.post('/api/tasks/' + first['task_ids'][0] + '/attempts', headers=headers,
                             json={'entry_mode': 'daily', 'started_at': datetime.now(UTC).isoformat()})
        assert result.status_code == 200
        db.close()


def test_free_replacement_is_per_kind_and_failed_new_request_keeps_current(database, monkeypatch):
    monkeypatch.setattr('app.plugins.free_practice.free_batches.schedule_batch', lambda *a, **kwargs: None)
    pool(database, 6, 'code')
    pool(database, 6, 'theory')
    database.commit()
    location = Path(database.execute('PRAGMA database_list').fetchone()[2])
    code = queue_batch(database, {**spec(), 'question_source': 'original'}, 'code')
    run_batch(location, code['id'])
    theory = queue_batch(database, {**spec('theory'), 'question_source': 'original'}, 'theory')
    run_batch(location, theory['id'])
    code_next = queue_batch(database, {**spec(), 'question_source': 'original'}, 'code-next')
    run_batch(location, code_next['id'])
    assert batch_state(database, code['id'])['result']['tasks'][0]['status'] == 'pending'
    assert batch_state(database, theory['id'])['result']['tasks'][0]['status'] == 'pending'
    with pytest.raises(ValueError, match='更新'):
        retry_batch(database, code['id'])
    monkeypatch.setattr('app.plugins.free_practice.free_batches.execute_free_request', lambda *a, **kwargs: (_ for _ in ()).throw(RuntimeError('synthetic outage')))
    failed = queue_batch(database, spec(), 'failed')
    run_batch(location, failed['id'])
    assert practice_state(database)['code']['result_batch']['id'] == code_next['id']
    assert batch_state(database, code_next['id'])['result']['tasks'][0]['status'] == 'pending'


def test_confirmed_free_result_finishes_across_midnight(database, monkeypatch):
    from app.plugins.free_practice.free_requests import execute_free_request
    monkeypatch.setattr('app.plugins.free_practice.free_batches.schedule_batch', lambda *a, **kwargs: None)
    pool(database, 4, 'code')
    database.commit()
    location = Path(database.execute('PRAGMA database_list').fetchone()[2])
    batch = queue_batch(database, {**spec(), 'question_source': 'original'}, 'late')
    tomorrow = local_today() + timedelta(days=1)
    def midnight(*args, **kwargs):
        result = execute_free_request(*args, **kwargs)
        monkeypatch.setattr('app.plugins.free_practice.free_batches.local_today', lambda: tomorrow)
        return result
    monkeypatch.setattr('app.plugins.free_practice.free_batches.execute_free_request', midnight)
    run_batch(location, batch['id'])
    assert batch_state(database, batch['id'])['status'] == 'complete'
    assert practice_state(database)['code']['result_batch']['id'] == batch['id']
    assert database.execute('SELECT status FROM task').fetchone()[0] == 'pending'


def test_review_page_has_separate_code_and_theory_collections(monkeypatch):
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources', list)
    with TestClient(app) as client:
        db = connect_database(app.state.database_path)
        for kind in ['code', 'theory']:
            pool(db, 1, kind)
            row = db.execute('SELECT q.id,v.review_basis_id FROM question q JOIN question_version v ON v.id=q.current_version_id WHERE q.question_type=?', (kind,)).fetchone()
            enter_review(db, row[0], row[1], 'user', datetime.now(UTC))
        db.commit()
        html = client.get('/review').text
        assert '代码复习 · 1 题' in html and '八股复习 · 1 题' in html
        assert 'data-review-kind="code"' in html and 'data-review-kind="theory"' in html
        assert html.count('data-review-question=') == 2
        assert db.execute('SELECT COUNT(*) FROM question_exposure').fetchone()[0] == 0
        db.close()


def test_completed_review_round_links_to_question_history(monkeypatch):
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources', list)
    with TestClient(app) as client:
        db = connect_database(app.state.database_path)
        pool(db, 1, 'code')
        row = db.execute('SELECT q.id,v.review_basis_id FROM question q JOIN question_version v '
                         'ON v.id=q.current_version_id').fetchone()
        enter_review(db, row['id'], row['review_basis_id'], 'user', datetime.now(UTC))
        db.execute("UPDATE review_round SET status='ended',end_reason='criteria_met'")
        db.commit()

        html = client.get('/review').text
        assert '已毕业与以前的代码复习' in html
        assert f'href="/questions/{row["id"]}/history#attempt-history"' in html
        assert client.get(f'/questions/{row["id"]}/history').status_code == 200
        assert db.execute('SELECT COUNT(*) FROM question_exposure').fetchone()[0] == 0
        db.close()


def test_review_history_shows_recent_rounds_first(monkeypatch):
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources', list)
    with TestClient(app) as client:
        db = connect_database(app.state.database_path)
        pool(db, 3, 'code')
        rows = db.execute('SELECT q.id,v.review_basis_id FROM question q JOIN question_version v '
                          'ON v.id=q.current_version_id ORDER BY q.rowid').fetchall()
        for index, row in enumerate(rows):
            started = datetime(2026, 9, 1 + index, tzinfo=UTC)
            ended = datetime(2026, 9, (5, 3, 4)[index], tzinfo=UTC)
            enter_review(db, row['id'], row['review_basis_id'], 'user', started)
            db.execute("UPDATE review_round SET status='ended',ended_at=?,end_reason='criteria_met' WHERE question_id=?",
                       (ended.isoformat(), row['id']))
        db.commit()

        html = client.get('/review').text
        assert html.index('Question 0') < html.index('Question 2') < html.index('Question 1')
        db.close()


def test_review_lists_keep_both_modules_and_archives_bounded(monkeypatch):
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources', list)
    with TestClient(app) as client:
        db = connect_database(app.state.database_path)
        for kind, count in [('code', 120), ('theory', 55)]:
            pool(db, count, kind)
            rows = db.execute('SELECT q.id,v.review_basis_id FROM question q JOIN question_version v '
                              'ON v.id=q.current_version_id WHERE q.question_type=? ORDER BY q.rowid', (kind,)).fetchall()
            for index, row in enumerate(rows):
                enter_review(db, row['id'], row['review_basis_id'], 'user', datetime.now(UTC))
                if kind == 'code' and index >= 65:
                    db.execute("UPDATE review_round SET status='ended',end_reason='criteria_met' WHERE question_id=?", (row['id'],))
        db.commit()

        first = client.get('/review?mastery=ungraded').text
        assert '代码复习 · 65 题' in first and '八股复习 · 55 题' in first
        assert first.count('data-review-question=') == 100
        assert first.split('id="review-code-history"', 1)[1].split('</details>', 1)[0].count('回答、备注与评价') == 50
        assert 'code_page=2' in first and 'theory_page=2' in first and 'code_history_page=2' in first
        assert 'mastery=ungraded' in first
        history_link = next(link for link in re.findall(r'href="([^"]+)"', first)
                            if 'code_history_page=2' in link)
        history_result = client.get(unescape(history_link).split('#', 1)[0]).text
        assert '<details id="review-code-history" open>' in history_result

        later = client.get('/review?mastery=ungraded&code_page=2&theory_page=2&code_history_page=2&archive=code').text
        assert later.count('data-review-question=') == 20
        assert later.split('id="review-code-history"', 1)[1].split('</details>', 1)[0].count('回答、备注与评价') == 5
        assert '<details id="review-code-history" open>' in later
        assert 'code_page=1' in later and 'theory_page=1' in later
        def shown(markup, kind):
            section = markup.split(f'id="review-{kind}"', 1)[1].split('</section>', 1)[0]
            active = set(re.findall(r'data-review-question="([^"]+)"', section))
            history = section.split(f'id="review-{kind}-history"', 1)[1].split('</details>', 1)[0]
            ended = set(re.findall(r'/questions/([^/]+)/history', history))
            return active, ended
        first_code, first_old = shown(first, 'code')
        later_code, later_old = shown(later, 'code')
        first_theory, _ = shown(first, 'theory')
        later_theory, _ = shown(later, 'theory')
        assert len(first_code | later_code) == 65 and not first_code & later_code
        assert len(first_theory | later_theory) == 55 and not first_theory & later_theory
        assert len(first_old | later_old) == 55 and not first_old & later_old
        assert db.execute('SELECT COUNT(*) FROM question_exposure').fetchone()[0] == 0
        db.close()


def test_review_hint_queries_are_constant(database):
    from app.learning.learning_clock import local_now
    from app.learning.review import review_hint_flags

    statements = []
    database.set_trace_callback(lambda statement: statements.append(statement)
                                if statement.lstrip().upper().startswith('SELECT') else None)
    try:
        assert review_hint_flags(database, local_now()) == (set(), set())
    finally:
        database.set_trace_callback(None)
    assert len(statements) == 2
