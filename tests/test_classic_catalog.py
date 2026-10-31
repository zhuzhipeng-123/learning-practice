"""Browse published questions before they appear in a practice batch."""

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.learning.catalog import published_questions
from app.learning.interview import InterviewError, add_turn, end_session, start_session
from app.learning.knowledge_editing import edit_knowledge
from app.learning.learning_clock import local_today
from app.learning.practice import start_attempt
from app.main import app
from app.plugins.knowledge_interview.interview_setup import (
    prepare_interview,
    prepare_pool_interview,
)
from app.plugins.today.tasks import create_daily_plan
from app.services.classic import set_classic
from app.storage.database import connect_database
from tests.test_student_workflow import pool


def test_source_catalog_finds_unpracticed_questions_without_revealing_answers(monkeypatch):
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources', list)
    with TestClient(app) as client:
        database = connect_database(app.state.database_path)
        pool(database, 55, 'theory')
        pool(database, 2, 'code')
        database.commit()
        first = client.get('/sources?question_type=theory')
        assert first.status_code == 200
        assert 'id="published-questions"' in first.text
        assert first.text.count('data-classic-question=') == 50
        assert 'Question 54' in first.text
        assert 'Answer' not in first.text
        second = client.get('/sources?question_type=theory&question_page=2')
        assert second.text.count('data-classic-question=') == 5
        assert 'Question 0' in second.text
        code_only = client.get('/sources?question_type=code')
        assert code_only.text.count('data-classic-question=') == 2
        found = client.get('/sources?question_type=theory&question_q=Question+17')
        assert found.text.count('data-classic-question=') == 1
        assert 'Question 17' in found.text
        assert client.get('/sources?question_q=%25').text.count('data-classic-question=') == 0
        assert database.execute('SELECT COUNT(*) FROM question_exposure').fetchone()[0] == 0
        database.close()


def test_custom_interview_without_reference_stays_out_of_classic_pool(database):
    session = prepare_interview(database, None, 'Explain my project', '', 'custom-no-reference')
    row = database.execute('SELECT q.id,v.material_status,v.reference_text FROM interview_session s '
                           'JOIN task t ON t.id=s.task_id JOIN question q ON q.id=t.question_id '
                           'JOIN question_version v ON v.id=q.current_version_id WHERE s.id=?',
                           (session['session_id'],)).fetchone()
    assert row['reference_text'] is None
    assert row['material_status'] == 'text_complete'
    set_classic(database, row['id'], True)
    assert published_questions(database)['total'] == 0
    with pytest.raises(ValueError, match='本地还没有可用题目'):
        prepare_pool_interview(database, 'classic', '', 'classic-without-reference')
    version_id = database.execute('SELECT current_version_id FROM question WHERE id=?',
                                  (row['id'],)).fetchone()[0]
    edit_knowledge(database, row['id'], version_id, 'Explain my project',
                   'A saved reference answer', '我的面试题', False, 'custom-reference-added')
    assert published_questions(database)['total'] == 1
    assert database.execute('SELECT status FROM interview_session WHERE id=?',
                            (session['session_id'],)).fetchone()[0] == 'active'
    with pytest.raises(ValueError, match='面试'):
        prepare_pool_interview(database, 'classic', '', 'classic-active-with-reference')
    end_session(database, session['session_id'], datetime.now(UTC))
    selected = prepare_pool_interview(database, 'classic', '', 'classic-with-reference')
    assert selected['message'] == ''
    assert selected['session_id'] != session['session_id']


def test_custom_interview_history_names_missing_reference(monkeypatch):
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources', list)
    with TestClient(app) as client:
        database = connect_database(app.state.database_path)
        session = prepare_interview(database, None, 'Explain my project', '', 'custom-history')
        question_id = database.execute('SELECT t.question_id FROM interview_session s '
                                       'JOIN task t ON t.id=s.task_id WHERE s.id=?',
                                       (session['session_id'],)).fetchone()[0]
        page = client.get(f'/questions/{question_id}/history')
        assert page.status_code == 200
        assert '当前还没有参考答案' in page.text
        assert '不会进入自动经典抽题' in page.text
        assert database.execute('SELECT COUNT(*) FROM question_exposure').fetchone()[0] == 0
        database.close()


def test_empty_classic_pool_requires_explicit_original_choice(database):
    pool(database, 1, 'theory')
    offered = prepare_pool_interview(database, 'classic', '', 'offer-original')
    assert offered == {'session_id': None, 'fallback_available': True,
                       'message': '当前没有可用的标记经典题。可以从原题库随机开始。'}
    assert database.execute('SELECT COUNT(*) FROM interview_session').fetchone()[0] == 0
    assert database.execute('SELECT COUNT(*) FROM task').fetchone()[0] == 0
    assert prepare_pool_interview(database, 'classic', '', 'offer-original') == offered
    review_offer = prepare_pool_interview(database, 'review', '', 'offer-review-original')
    assert review_offer['session_id'] is None and review_offer['fallback_available']
    assert database.execute('SELECT COUNT(*) FROM interview_session').fetchone()[0] == 0
    started = prepare_pool_interview(database, 'original', '', 'accept-original')
    assert started['session_id']
    assert database.execute('SELECT COUNT(*) FROM interview_session').fetchone()[0] == 1


@pytest.mark.parametrize('origin', ['daily', 'free_practice'])
def test_new_interview_reuses_unfinished_carried_practice_task(database, origin):
    pool(database, 1, 'theory')
    old = create_daily_plan(database, local_today() - timedelta(days=1), 0, 1, {}, 'old-plan')['tasks'][0]
    database.execute('UPDATE task SET origin=? WHERE id=?', (origin, old['id']))
    session = prepare_interview(database, old['question_id'], '', '', 'today-interview')
    new_task = database.execute('SELECT t.* FROM task t JOIN interview_session s ON s.task_id=t.id '
                                'WHERE s.id=?', (session['session_id'],)).fetchone()
    assert new_task['id'] == old['id']
    assert new_task['origin'] == origin
    assert database.execute('SELECT status FROM task WHERE id=?', (old['id'],)).fetchone()[0] == 'pending'
    add_turn(database, session['session_id'], 'user', 'My answer', datetime.now(UTC))
    assert database.execute('SELECT status FROM task WHERE id=?', (old['id'],)).fetchone()[0] == 'completed'
    assert database.execute('SELECT status FROM task WHERE id=?', (new_task['id'],)).fetchone()[0] == 'completed'


def test_new_interview_cannot_complete_an_unsubmitted_practice_attempt(database):
    pool(database, 1, 'theory')
    task = create_daily_plan(database, local_today(), 0, 1, {}, 'started-plan')['tasks'][0]
    attempt_id = start_attempt(database, task['id'], 'daily', datetime.now(UTC))
    with pytest.raises(InterviewError, match='未提交'):
        prepare_interview(database, task['question_id'], '', '', 'interview-over-draft')
    assert database.execute('SELECT COUNT(*) FROM interview_session').fetchone()[0] == 0
    assert database.execute('SELECT status FROM task WHERE id=?', (task['id'],)).fetchone()[0] == 'in_progress'
    assert database.execute('SELECT submitted_at FROM attempt WHERE id=?', (attempt_id,)).fetchone()[0] is None


def test_interview_answer_cannot_complete_later_unsubmitted_practice_attempt(database):
    pool(database, 1, 'theory')
    task = create_daily_plan(database, local_today(), 0, 1, {}, 'later-draft-plan')['tasks'][0]
    session_id = start_session(database, task['id'], datetime.now(UTC))
    attempt_id = start_attempt(database, task['id'], 'daily', datetime.now(UTC))
    with pytest.raises(InterviewError, match='未提交'):
        add_turn(database, session_id, 'user', 'Interview answer', datetime.now(UTC))
    assert database.execute('SELECT COUNT(*) FROM interview_turn WHERE session_id=?', (session_id,)).fetchone()[0] == 0
    assert database.execute('SELECT status FROM task WHERE id=?', (task['id'],)).fetchone()[0] == 'in_progress'
    assert database.execute('SELECT submitted_at FROM attempt WHERE id=?', (attempt_id,)).fetchone()[0] is None


def test_interview_routes_report_unsubmitted_practice_conflict(monkeypatch):
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources', list)
    with TestClient(app) as client:
        database = connect_database(app.state.database_path)
        pool(database, 2, 'theory')
        tasks = create_daily_plan(database, local_today(), 0, 2, {}, 'http-draft-plan')['tasks']
        task = tasks[0]
        start_attempt(database, task['id'], 'daily', datetime.now(UTC))
        session_id = start_session(database, tasks[1]['id'], datetime.now(UTC))
        start_attempt(database, tasks[1]['id'], 'daily', datetime.now(UTC))
        database.commit()
        prepared = client.post('/api/interviews/prepare',
                               json={'question_id': task['question_id'], 'custom_question': '', 'job_focus': ''},
                               headers={'Idempotency-Key': 'http-draft-prepare',
                                        'X-Requested-With': 'learning-practice'})
        opened = client.post('/api/interviews',
                             json={'task_id': task['id'], 'created_at': datetime.now(UTC).isoformat()},
                             headers={'X-Requested-With': 'learning-practice'})
        turn = client.post(f'/api/interviews/{session_id}/turns',
                           json={'role': 'user', 'content': 'My interview answer',
                                 'created_at': datetime.now(UTC).isoformat()},
                           headers={'X-Requested-With': 'learning-practice'})
        assert prepared.status_code == opened.status_code == turn.status_code == 409
        assert '未提交' in prepared.json()['detail'] and '未提交' in opened.json()['detail']
        assert '未提交' in turn.json()['detail']
        assert database.execute('SELECT COUNT(*) FROM interview_turn').fetchone()[0] == 0
        database.close()


def test_interview_pool_skips_questions_with_unsubmitted_current_practice(database, monkeypatch):
    pool(database, 2, 'theory')
    task = create_daily_plan(database, local_today(), 0, 1, {}, 'pool-draft-plan')['tasks'][0]
    blocked_id = task['question_id']
    database.execute('UPDATE question SET is_classic=1 WHERE id=?', (blocked_id,))
    start_attempt(database, task['id'], 'daily', datetime.now(UTC))
    def choose_blocked_if_present(rows):
        return next((row for row in rows if row['id'] == blocked_id), rows[0])
    monkeypatch.setattr('app.plugins.knowledge_interview.interview_setup.random.choice', choose_blocked_if_present)
    offer = prepare_pool_interview(database, 'classic', '', 'blocked-classic')
    assert offer['fallback_available'] and offer['session_id'] is None
    started = prepare_pool_interview(database, 'original', '', 'safe-original')
    selected = database.execute('SELECT t.question_id FROM task t JOIN interview_session s ON s.task_id=t.id '
                                'WHERE s.id=?', (started['session_id'],)).fetchone()[0]
    assert selected != blocked_id


def test_original_interview_pool_explains_when_every_question_has_a_draft(database):
    pool(database, 1, 'theory')
    task = create_daily_plan(database, local_today(), 0, 1, {}, 'only-draft-plan')['tasks'][0]
    start_attempt(database, task['id'], 'daily', datetime.now(UTC))
    with pytest.raises(ValueError, match='未提交的练习答文'):
        prepare_pool_interview(database, 'original', '', 'only-draft-interview')
    assert database.execute('SELECT COUNT(*) FROM interview_session').fetchone()[0] == 0
