"""Behavior regressions from the September review, using isolated real SQLite."""

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from app.learning.learning_clock import local_today
from app.learning.practice import PracticeError, add_question_to_review, start_attempt
from app.learning.review import exposed_recently, review_hint_flags
from app.learning.review_tasks import start_review_task
from app.learning.task_allocation import add_tasks
from app.main import app
from app.parsers.docx import parse_docx_blocks
from app.plugins.free_practice.practice_selection import validate_selection
from app.plugins.today.tasks import create_daily_plan
from app.storage.database import connect_database
from tests.test_practice_review import seed_question


def text_block(key, text, kind=2):
    name = {2: 'text', 3: 'heading1', 4: 'heading2', 5: 'heading3'}.get(kind, 'text')
    return {'block_id': key, 'block_type': kind,
            name: {'elements': [{'text_run': {'content': text}}]}}


@pytest.mark.parametrize('zone', ['UTC', 'Asia/Shanghai', 'Asia/Tokyo'])
def test_exposure_compares_absolute_instants(database, zone):
    question = seed_question(database, 'theory')
    now = datetime(2026, 9, 12, 12, tzinfo=UTC)
    database.execute('INSERT INTO question_exposure VALUES (?,?)',
                     (question, (now - timedelta(hours=20)).isoformat()))
    assert exposed_recently(database, question, now.astimezone(ZoneInfo(zone)))
    assert not exposed_recently(database, question, now + timedelta(hours=4))


@pytest.mark.parametrize('at,elapsed_minutes,expected', [
    (datetime(2026, 3, 8, 3, 30, tzinfo=ZoneInfo('America/New_York')), 1410, True),
    (datetime(2026, 11, 1, 1, 30, tzinfo=ZoneInfo('America/New_York'), fold=1), 1470, False),
])
def test_review_hint_matches_absolute_exposure_window_at_dst(database, at, elapsed_minutes, expected):
    question = seed_question(database, 'theory')
    exposed_at = at.astimezone(UTC) - timedelta(minutes=elapsed_minutes)
    database.execute('INSERT INTO question_exposure VALUES (?,?)',
                     (question, exposed_at.isoformat()))
    _, hinted_questions = review_hint_flags(database, at)
    assert (question in hinted_questions) is expected
    assert exposed_recently(database, question, at) is expected


def test_review_version_conflict_returns_existing_without_duplicate(database):
    question = seed_question(database, 'theory')
    add_question_to_review(database, question, 'test', datetime.now(UTC))
    version = dict(database.execute('SELECT * FROM question_version').fetchone())
    database.execute('INSERT INTO review_basis VALUES (?,?,?,?)',
                     ('new-basis', question, 'changed-reference', datetime.now(UTC).isoformat()))
    version.update(id='new-version', review_basis_id='new-basis', content_hash='changed')
    database.execute('INSERT INTO question_version VALUES (?,?,?,?,?,?,?,?,?,?,?)', tuple(version.values()))
    database.execute('UPDATE question SET current_version_id=? WHERE id=?', ('new-version', question))
    database.commit()
    plan = create_daily_plan(database, date(2026, 9, 12), 0, 1, {}, 'today')
    result = start_review_task(database, question, date(2026, 9, 12), 'review')
    assert result['task_id'] == plan['tasks'][0]['id']
    assert result['version_conflict'] is True
    assert database.execute('SELECT COUNT(*) FROM task').fetchone()[0] == 1
    assert database.execute('SELECT added_target FROM daily_plan').fetchone()[0] == 0


@pytest.mark.parametrize('origin,day_offset,should_create', [
    ('daily', -1, True), ('free_practice', -1, True), ('review', -1, False),
    ('daily', 0, False), ('free_practice', 0, False),
    ('daily', 1, True), ('free_practice', 1, True),
])
def test_review_entry_reuses_only_current_day_practice_tasks(
    database, monkeypatch, origin, day_offset, should_create,
):
    question = seed_question(database, 'theory')
    add_question_to_review(database, question, 'test', datetime.now(UTC))
    today = local_today()
    monkeypatch.setattr('app.learning.practice.local_today', lambda: today)
    plan_day = today + timedelta(days=day_offset)
    if origin == 'daily':
        old_task = create_daily_plan(database, plan_day, 0, 1, {}, 'old-plan')['tasks'][0]['id']
    else:
        plan = create_daily_plan(database, plan_day, 0, 0, {}, 'old-plan')
        old_task = add_tasks(database, plan['plan_id'], [question], origin, 'old-task')['created_task_ids'][0]
    if should_create and day_offset < 0:
        with pytest.raises(PracticeError, match='跨天过期'):
            start_attempt(database, old_task, 'review', datetime.now(UTC))

    result = start_review_task(database, question, today, f'new-review-{origin}')
    assert result['created'] is should_create
    assert (result['task_id'] != old_task) is should_create
    task = database.execute('SELECT t.origin,p.plan_date FROM task t JOIN daily_plan p '
                            'ON p.id=t.plan_id WHERE t.id=?', (result['task_id'],)).fetchone()
    assert task['origin'] == ('review' if should_create else origin)
    assert task['plan_date'] == (today if should_create else plan_day).isoformat()
    assert start_attempt(database, result['task_id'], 'review', datetime.now(UTC))


def test_review_request_from_prior_day_guides_new_click(monkeypatch):
    first_day = date(2026, 9, 11)
    second_day = first_day + timedelta(days=1)
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources', list)
    with TestClient(app) as client, connect_database(app.state.database_path) as database:
        question = seed_question(database, 'theory')
        add_question_to_review(database, question, 'test', datetime.now(UTC))
        old_task = create_daily_plan(database, first_day, 0, 1, {}, 'old-day')['tasks'][0]['id']
        database.commit()
        monkeypatch.setattr('app.plugins.review.api.local_today', lambda: first_day)
        monkeypatch.setattr('app.plugins.today.current_practice.local_today', lambda: first_day)
        monkeypatch.setattr('app.learning.lifecycle.local_today', lambda: first_day)
        url = f'/api/questions/{question}/start-review'
        headers = {'X-Requested-With': 'learning-practice', 'Idempotency-Key': 'lost-response'}
        first = client.post(url, headers=headers)
        assert first.status_code == 200 and first.json()['task_id'] == old_task
        original_result = database.execute('SELECT result_json FROM idempotency_record WHERE request_key=?',
                                           ('lost-response',)).fetchone()[0]

        monkeypatch.setattr('app.plugins.review.api.local_today', lambda: second_day)
        monkeypatch.setattr('app.plugins.today.current_practice.local_today', lambda: second_day)
        monkeypatch.setattr('app.learning.lifecycle.local_today', lambda: second_day)
        monkeypatch.setattr('app.learning.practice.local_today', lambda: second_day)
        replay = client.post(url, headers=headers)
        assert replay.status_code == 409
        assert '再点一次' in replay.json()['detail']
        assert database.execute('SELECT result_json FROM idempotency_record WHERE request_key=?',
                                ('lost-response',)).fetchone()[0] == original_result
        assert database.execute('SELECT COUNT(*) FROM task').fetchone()[0] == 1
        assert database.execute('SELECT status FROM task WHERE id=?', (old_task,)).fetchone()[0] == 'cancelled'
        fresh = client.post(url, headers=headers | {'Idempotency-Key': 'new-day'})
        assert fresh.status_code == 200 and fresh.json()['task_id'] != old_task
        assert client.post(url, headers=headers | {'Idempotency-Key': 'new-day'}).json() == fresh.json()
        assert start_attempt(database, fresh.json()['task_id'], 'review', datetime.now(UTC))


@pytest.mark.parametrize('tail', [
    [text_block(f'p{i}', 'reference') for i in range(201)],
    [text_block('p', 'See the necessary table'), {'block_id': 'unknown', 'block_type': 999}],
    [text_block('p', 'See the necessary table'), {'block_id': 'table', 'block_type': 31}],
])
def test_incomplete_reference_never_claims_complete(tail):
    blocks = [text_block('module', 'Module', 3), text_block('question', 'Explain?', 5), *tail]
    result = parse_docx_blocks('source', 'document', 'theory', blocks)
    questions = [*result.published, *result.candidates]
    assert len(questions) == 1
    assert questions[0].material_status != 'complete'


def test_topic_matching_returns_pool_larger_than_draw():
    context = {'count': 3, 'questions': [{'id': str(i)} for i in range(20)]}
    assert len(validate_selection(context, {'question_ids': [str(i) for i in range(20)]})) == 20


def test_random_sampling_changes_members_and_request_retry_stays_stable(database):
    from app.plugins.free_practice.free_practice import add_free_practice
    from tests.test_student_workflow import pool
    pool(database, 20)
    plan = create_daily_plan(database, date(2026, 9, 12), 0, 0, {}, 'plan')
    candidates = [row[0] for row in database.execute('SELECT id FROM question')]
    memberships = set()
    for seed in range(5):
        database.execute('SAVEPOINT sample')
        first = add_free_practice(database, plan['plan_id'], 'topic', 3, 'sample', False, True, seed, candidates)
        again = add_free_practice(database, plan['plan_id'], 'topic', 3, 'sample', False, True, seed+50, candidates)
        assert again == first
        memberships.add(tuple(sorted(row[0] for row in database.execute('SELECT question_id FROM task'))))
        database.execute('ROLLBACK TO sample')
        database.execute('RELEASE sample')
    assert len(memberships) > 1
