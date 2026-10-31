"""Cross-entry adversarial checks for initial learning and review scheduling."""
from datetime import UTC, datetime, timedelta

import pytest

from app.learning.interview import add_turn, end_session, start_session
from app.learning.learning_clock import local_date
from app.learning.review import enter_review, get_active_round
from app.learning.review_schedule import schedule_states
from app.learning.task_allocation import add_tasks, ensure_daily_plan
from app.plugins.today.tasks import _select_questions
from tests.test_student_workflow import pool

START = datetime(2026, 1, 1, 8, tzinfo=UTC)


def interview(database, kind):
    pool(database, 1, kind)
    question = database.execute('SELECT id FROM question').fetchone()[0]
    plan = ensure_daily_plan(database, local_date(START), 'audit-plan')
    task = add_tasks(database, plan['plan_id'], [question], 'interview', 'audit-task')['created_task_ids'][0]
    return question, start_session(database, task, START)


@pytest.mark.parametrize('kind', ['code', 'theory'])
def test_first_interview_answer_keeps_question_in_due_review_pool(database, monkeypatch, kind):
    import random
    question, session = interview(database, kind)
    add_turn(database, session, 'assistant', 'Explain the solution.', START)
    assert get_active_round(database, question) is None
    at = START + timedelta(minutes=1)
    turn = add_turn(database, session, 'user', 'My actual explanation.', at, 'audit-answer')
    active = get_active_round(database, question)
    assert active is not None, 'A submitted interview answer is neither new nor enrolled for later review'
    assert database.execute('SELECT COUNT(*) FROM attempt').fetchone()[0] == 0
    assert database.execute('SELECT COUNT(*) FROM valid_review_pass').fetchone()[0] == 0
    state = schedule_states(database, now=at)[active['id']]
    assert state['streak_count'] == 0 and state['card']['last_review'] is None
    assert not state['eligible_now']
    assert add_turn(database, session, 'user', 'My actual explanation.', at, 'audit-answer') == turn
    assert database.execute('SELECT COUNT(*) FROM review_round').fetchone()[0] == 1
    end_session(database, session, at + timedelta(hours=1))
    class Clock:
        @staticmethod
        def now(tz=None):
            return (at + timedelta(days=2)).astimezone(tz)
    monkeypatch.setattr('app.plugins.today.tasks.datetime', Clock)
    selected, _ = _select_questions(database, int(kind == 'code'), int(kind == 'theory'), {}, random.Random(1), old_percent=100)
    assert [item['id'] for item in selected] == [question]
    assert not selected[0]['is_new']


@pytest.mark.parametrize('kind', ['code', 'theory'])
def test_interview_learning_preserves_existing_frozen_review_basis(database, kind):
    from tests.learning_fixtures import new_version
    question, session = interview(database, kind)
    basis = database.execute('SELECT review_basis_id FROM question_version').fetchone()[0]
    original = enter_review(database, question, basis, 'manual', START-timedelta(days=3))
    policy = tuple(database.execute('SELECT * FROM review_schedule_policy').fetchone())
    new_version(database, question)
    add_turn(database, session, 'user', 'My answer to the frozen interview question.', START, 'frozen-answer')
    assert get_active_round(database, question)['id'] == original
    assert tuple(database.execute('SELECT * FROM review_schedule_policy').fetchone()) == policy
    assert database.execute('SELECT COUNT(*) FROM valid_review_pass').fetchone()[0] == 0


@pytest.mark.parametrize('kind', ['code', 'theory'])
def test_daily_draw_does_not_duplicate_a_question_in_an_active_interview(database, monkeypatch, kind):
    import random
    question, session = interview(database, kind)
    basis = database.execute('SELECT review_basis_id FROM question_version').fetchone()[0]
    enter_review(database, question, basis, 'manual', START-timedelta(days=3))
    add_turn(database, session, 'user', 'An answer, with follow-up still ongoing.', START, 'ongoing-answer')
    class Clock:
        @staticmethod
        def now(tz=None):
            return (START + timedelta(days=2)).astimezone(tz)
    monkeypatch.setattr('app.plugins.today.tasks.datetime', Clock)
    selected, _ = _select_questions(database, int(kind == 'code'), int(kind == 'theory'), {}, random.Random(1), old_percent=100)
    assert selected == [], 'The review page blocks the active interview, but daily draw duplicates it'
    end_session(database, session, START + timedelta(days=2))
    selected, _ = _select_questions(database, int(kind == 'code'), int(kind == 'theory'), {}, random.Random(1), old_percent=100)
    assert [item['id'] for item in selected] == [question]


@pytest.mark.parametrize('kind', ['code', 'theory'])
def test_stale_review_button_cannot_create_parallel_task_during_interview(database, kind):
    from app.learning.review_tasks import start_review_task
    question, session = interview(database, kind)
    basis = database.execute('SELECT review_basis_id FROM question_version').fetchone()[0]
    enter_review(database, question, basis, 'manual', START-timedelta(days=3))
    add_turn(database, session, 'user', 'Still answering follow-up questions.', START, 'stale-button-answer')
    before = database.execute('SELECT COUNT(*) FROM task').fetchone()[0]
    with pytest.raises(ValueError, match='面试'):
        start_review_task(database, question, local_date(START), 'stale-review-button')
    assert database.execute('SELECT COUNT(*) FROM task').fetchone()[0] == before
    assert not database.execute("SELECT 1 FROM idempotency_record WHERE request_key='stale-review-button'").fetchone()
    end_session(database, session, START+timedelta(hours=1))
    assert start_review_task(database, question, local_date(START), 'after-interview')['created']


def test_old_interview_receipt_replays_without_backfilling_review(database):
    from app.core.idempotency import _save_idempotent
    question, session = interview(database, 'theory')
    database.execute('INSERT INTO interview_turn VALUES (?,?,?,?,?)', ('legacy-turn', session, 'user', 'Already saved.', START.isoformat()))
    database.execute("UPDATE task SET status='completed' WHERE id=(SELECT task_id FROM interview_session WHERE id=?)", (session,))
    database.execute('UPDATE question SET first_submitted_at=? WHERE id=?', (START.isoformat(), question))
    _save_idempotent(database, 'legacy-answer', 'interview_turn', {'session_id':session,'role':'user','content':'Already saved.'}, {'turn_id':'legacy-turn'}, START.isoformat())
    end_session(database, session, START+timedelta(hours=1))
    before = database.total_changes
    assert add_turn(database, session, 'user', 'Already saved.', START+timedelta(days=2), 'legacy-answer') == 'legacy-turn'
    assert database.total_changes == before
    assert get_active_round(database, question) is None


@pytest.mark.parametrize('result', ['can_solve', 'cannot_solve'])
def test_interview_code_self_assessment_does_not_grant_independent_pass(database, result):
    from app.learning.interview_assessment import assess_code
    question, session = interview(database, 'code')
    add_turn(database, session, 'user', 'My explanation.', START, 'self-answer')
    active = get_active_round(database, question)['id']
    response = assess_code(database, session, result, 'Self-assessment note', 'self-assessment')
    assert assess_code(database, session, result, 'Self-assessment note', 'self-assessment') == response
    assert not response['counted_as_review_pass']
    assert get_active_round(database, question)['id'] == active
    assert database.execute('SELECT COUNT(*) FROM valid_review_pass').fetchone()[0] == 0


def test_saved_review_receipt_recovers_before_new_interview_guard(database):
    from app.learning.review_tasks import start_review_task
    question, session = interview(database, 'code')
    # Reconstruct an already-committed old review receipt, as after a lost response.
    from app.core.idempotency import _save_idempotent
    task = database.execute('SELECT task_id FROM interview_session WHERE id=?', (session,)).fetchone()[0]
    result = {'task_id':task,'created':False}
    _save_idempotent(database, 'old-review', 'start_review', {'question_id':question,'plan_date':local_date(START).isoformat()}, result, START.isoformat())
    before = database.total_changes
    assert start_review_task(database, question, local_date(START), 'old-review') == result
    assert database.total_changes == before


def test_new_interview_basis_does_not_replace_an_active_old_round(database):
    from tests.learning_fixtures import new_version
    pool(database, 1, 'theory')
    question = database.execute('SELECT id FROM question').fetchone()[0]
    basis = database.execute('SELECT review_basis_id FROM question_version').fetchone()[0]
    original = enter_review(database, question, basis, 'manual', START-timedelta(days=3))
    new_version(database, question)
    plan = ensure_daily_plan(database, local_date(START), 'new-basis-plan')
    task = add_tasks(database, plan['plan_id'], [question], 'interview', 'new-basis-task')['created_task_ids'][0]
    session = start_session(database, task, START)
    add_turn(database, session, 'user', 'An answer to the new frozen version.', START, 'new-basis-answer')
    assert get_active_round(database, question)['id'] == original
    assert get_active_round(database, question)['review_basis_id'] == basis
    assert database.execute('SELECT COUNT(*) FROM review_schedule_policy').fetchone()[0] == 1


@pytest.mark.parametrize('selection', ['original', 'classic', 'review'])
def test_interview_pools_choose_available_question_over_active_session(database, monkeypatch, selection):
    from app.plugins.knowledge_interview.interview_setup import prepare_pool_interview
    pool(database, 2, 'theory')
    questions = [row[0] for row in database.execute('SELECT id FROM question ORDER BY rowid')]
    blocked, available = questions
    database.execute('UPDATE question SET is_classic=1')
    for row in database.execute('SELECT question_id,review_basis_id FROM question_version').fetchall():
        enter_review(database, row['question_id'], row['review_basis_id'], 'manual', START)
    plan = ensure_daily_plan(database, local_date(START), 'pool-occupancy-plan')
    task = add_tasks(database, plan['plan_id'], [blocked], 'interview', 'pool-occupancy-task')['created_task_ids'][0]
    session = start_session(database, task, START)
    add_turn(database, session, 'user', 'Follow-up is still ongoing.', START, 'pool-occupancy-answer')
    def prefer_blocked(rows):
        return next((row for row in rows if row['id'] == blocked), rows[0])
    monkeypatch.setattr('app.plugins.knowledge_interview.interview_setup.random.choice', prefer_blocked)
    result = prepare_pool_interview(database, selection, '', 'pool-occupancy-select')
    selected = database.execute('SELECT t.question_id FROM interview_session s JOIN task t ON t.id=s.task_id '
                                'WHERE s.id=?', (result['session_id'],)).fetchone()[0]
    assert selected == available
    assert database.execute("SELECT COUNT(*) FROM interview_session WHERE status='active'").fetchone()[0] == 2


def test_direct_session_rejects_other_task_for_same_question_and_reuses_original(database):
    from app.learning.interview import InterviewError
    question, session = interview(database, 'theory')
    original_task = database.execute('SELECT task_id FROM interview_session WHERE id=?', (session,)).fetchone()[0]
    add_turn(database, session, 'user', 'My ongoing answer.', START, 'direct-occupancy-answer')
    plan = ensure_daily_plan(database, local_date(START), 'direct-occupancy-plan')
    other = add_tasks(database, plan['plan_id'], [question], 'interview', 'direct-occupancy-task')['created_task_ids'][0]
    before = database.total_changes
    with pytest.raises(InterviewError, match='面试'):
        start_session(database, other, START)
    assert database.total_changes == before
    assert start_session(database, original_task, START) == session
    assert database.execute('SELECT COUNT(*) FROM interview_session').fetchone()[0] == 1
    end_session(database, session, START + timedelta(hours=1))
    assert start_session(database, other, START + timedelta(hours=1)) != session


def test_preparation_conflict_rolls_back_allocation_but_old_receipt_recovers(database):
    from app.learning.interview import InterviewError
    from app.plugins.knowledge_interview.interview_setup import prepare_interview
    pool(database, 1, 'theory')
    question = database.execute('SELECT id FROM question').fetchone()[0]
    original = prepare_interview(database, question, '', 'Original focus', 'prepare-occupancy')
    add_turn(database, original['session_id'], 'user', 'My saved answer.', START, 'prepare-occupancy-answer')
    tables = ('task', 'daily_plan', 'interview_session', 'interview_setup', 'idempotency_record')
    before = {name: [tuple(row) for row in database.execute(f'SELECT rowid,* FROM {name} ORDER BY rowid')]
              for name in tables}
    with pytest.raises(InterviewError, match='面试'):
        prepare_interview(database, question, '', 'New focus', 'prepare-occupancy-conflict')
    assert before == {name: [tuple(row) for row in database.execute(f'SELECT rowid,* FROM {name} ORDER BY rowid')]
                      for name in tables}
    assert prepare_interview(database, question, '', 'Original focus', 'prepare-occupancy') == original
    assert database.execute('SELECT job_focus FROM interview_setup').fetchone()[0] == 'Original focus'


@pytest.mark.parametrize('selection', ['original', 'classic', 'review'])
def test_interview_pool_explains_active_session_when_no_other_original(database, selection):
    from app.plugins.knowledge_interview.interview_setup import prepare_pool_interview
    question, session = interview(database, 'theory')
    database.execute('UPDATE question SET is_classic=1 WHERE id=?', (question,))
    add_turn(database, session, 'user', 'My ongoing answer.', START, 'only-active-answer')
    before = database.total_changes
    with pytest.raises(ValueError, match='面试'):
        prepare_pool_interview(database, selection, '', 'only-active-pool')
    assert database.total_changes == before
