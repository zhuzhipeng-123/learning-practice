from contextlib import closing
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.core.backup_status import backup_status
from app.core.exports import export_learning_data
from app.domain import Submission
from app.learning.dashboard import activity_counts
from app.learning.exposure import expose_questions
from app.learning.history import question_history
from app.learning.learning_clock import local_date
from app.learning.practice import (
    PracticeError,
    adopt_theory_evaluation,
    start_attempt,
    submit_theory,
)
from app.learning.reflections import activity_timeline
from app.learning.review import enter_review, get_active_round
from app.learning.review_schedule import schedule_states
from app.learning.review_tasks import start_review_task
from app.learning.search import learning_search
from app.learning.task_allocation import add_tasks, ensure_daily_plan
from app.learning.theory_design_help import reveal_design_help
from app.learning.theory_design_submission import submit_design_progress
from app.main import app
from app.plugins.assessment.evaluation_jobs import run_evaluation_job
from app.plugins.reflection.context import reflection_context
from app.plugins.review.suggestions import review_suggestions
from app.storage.database import connect_database, initialize_database
from scripts.restore_backup import restore_backup
from tests.helpers import HEADERS, disable
from tests.learning_fixtures import NOW, new_version
from tests.theory_design_fixtures import (
    DESIGN_ID,
    evaluation_model,
    evaluation_response,
    prepared_design,
    store_design,
)


def answers(first='  用户独有答案🙂  ', second_state='answered'):
    return {'answers': [{'part_key': 'p1', 'state': 'answered', 'answer_text': first},
                        {'part_key': 'p2', 'state': second_state,
                         'answer_text': '第二个用户答案' if second_state == 'answered' else ''}],
            'note': '用户独有备注'}


def context(db, task):
    return db.execute('SELECT t.question_id,v.review_basis_id FROM task t '
                      'JOIN question_version v ON v.id=t.question_version_id WHERE t.id=?', (task,)).fetchone()


def start_guided(db, task, digest, at, design_id=DESIGN_ID, entry='daily'):
    return start_attempt(db, task, entry, at, presentation='guided', design_id=design_id, output_hash=digest)


def commit_guided(db, task, design, at, monkeypatch, *, progress=None, key='evidence'):
    monkeypatch.setattr('app.learning.theory_design_submission.datetime', SimpleNamespace(now=lambda _: at))
    return submit_design_progress(db, task, design, 1, progress or answers(), key)


@pytest.fixture
def ui(monkeypatch):
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources', list)
    with TestClient(app) as client, closing(connect_database(app.state.database_path)) as db:
        yield client, db


def test_explicit_help_commits_parent_exposure_and_private_text_is_absent_from_default_reads(ui, monkeypatch):
    client, db = ui
    now = datetime.now(UTC)
    task, other, digest, _ = prepared_design(db)
    question, basis = context(db, task)
    round_id = enter_review(db, question, basis, 'manual', now - timedelta(days=1))
    db.commit()
    identity = start_guided(db, task, digest, now)
    url = f'/api/tasks/{task}/theory-design/help'
    secret = ('私有讲解', '私有提示', '含有线索', '纯题意澄清')
    for path in (f'/api/tasks/{task}/theory-design', f'/api/tasks/{task}/theory-design/draft', f'/practice/{task}'):
        read = client.get(path)
        assert read.status_code == 200 and all(text not in read.text for text in secret)
    body = {'design_id': DESIGN_ID, 'part_key': 'p1', 'kind': 'clarification'}
    assert client.post(url, headers=HEADERS, json={**body, 'design_id': 'wrong'}).status_code == 409
    assert client.post(url, headers=HEADERS, json={**body, 'part_key': 'p9'}).status_code == 404
    assert client.post(f'/api/tasks/{other}/theory-design/help', headers=HEADERS, json=body).status_code == 409
    clear = client.post(url, headers=HEADERS, json=body)
    assert clear.json() == {'part_key': 'p1', 'kind': 'clarification', 'text': secret[3], 'answer_exposed': False}
    assert clear.headers['cache-control'] == 'no-store'
    assert db.execute('SELECT COUNT(*) FROM answer_exposure').fetchone()[0] == 0
    unclear = client.post(url, headers=HEADERS, json={**body, 'part_key': 'p2'})
    assert unclear.json() == {'part_key': 'p2', 'kind': 'hint', 'text': secret[2], 'answer_exposed': True}
    explanation = client.post(url, headers=HEADERS, json={**body, 'kind': 'explanation'})
    assert explanation.json()['text'] == secret[0] and explanation.headers['cache-control'] == 'no-store'
    with closing(connect_database(app.state.database_path)) as reopened:
        assert reopened.execute('SELECT COUNT(*) FROM answer_exposure WHERE attempt_id=?', (identity,)).fetchone()[0] == 2
    later = datetime.now(UTC) + timedelta(days=2)
    result = commit_guided(db, task, DESIGN_ID, later, monkeypatch)
    assert result['attempt_id'] == identity
    adopt_theory_evaluation(db, identity, 'aligned', later, corrected_by_user=True)
    assert db.execute('SELECT COUNT(*) FROM valid_review_pass').fetchone()[0] == 0
    assert schedule_states(db, now=later + timedelta(seconds=1))[round_id]['streak_count'] == 0


def test_help_exposure_failure_rolls_back_before_text_is_returned(ui, monkeypatch):
    from app.learning.practice import expose_answer
    _, db = ui
    task, _, digest, _ = prepared_design(db)
    start_guided(db, task, digest, datetime.now(UTC))

    def abort(connection, *args, **kwargs):
        expose_answer(connection, *args, **kwargs)
        raise RuntimeError('synthetic exposure storage failure')

    monkeypatch.setattr('app.learning.theory_design_help.expose_answer', abort)
    observer = TestClient(app, raise_server_exceptions=False)
    try:
        response = observer.post(f'/api/tasks/{task}/theory-design/help', headers=HEADERS,
                                 json={'design_id': DESIGN_ID, 'part_key': 'p1', 'kind': 'hint'})
    finally:
        observer.close()
    assert response.status_code == 500 and '私有提示' not in response.text
    assert db.execute('SELECT COUNT(*) FROM answer_exposure').fetchone()[0] == 0
    assert db.execute('SELECT answer_exposed_at FROM attempt').fetchone()[0] is None


@pytest.mark.parametrize('minutes,success', [(1439, False), (1440, True), (1441, True)])
def test_guided_exposure_window_uses_exact_elapsed_time(database, monkeypatch, minutes, success):
    task, _, digest, _ = prepared_design(database, day=NOW.date())
    question, basis = context(database, task)
    round_id = enter_review(database, question, basis, 'manual', NOW - timedelta(days=3))
    database.commit()
    start_guided(database, task, digest, NOW - timedelta(minutes=2))
    expose_questions(database, [question], (NOW - timedelta(minutes=minutes)).isoformat())
    saved = commit_guided(database, task, DESIGN_ID, NOW, monkeypatch)
    adopt_theory_evaluation(database, saved['attempt_id'], 'aligned', NOW, corrected_by_user=True)
    assert schedule_states(database, now=NOW)[round_id]['streak_count'] == int(success)
    assert database.execute('SELECT COUNT(*) FROM valid_review_pass').fetchone()[0] == int(success)


def test_guided_history_search_reflection_and_backup_use_only_saved_learning_evidence(ui, monkeypatch, tmp_path):
    client, db = ui
    now = datetime.now(UTC)
    task, other, digest, _ = prepared_design(db)
    question, basis = context(db, task)
    round_id = enter_review(db, question, basis, 'manual', now - timedelta(days=1))
    db.commit()
    identity = start_guided(db, task, digest, now)
    other_design = 'fixture-design-' + other
    start_guided(db, other, store_design(db, other), now, other_design)
    db.commit()
    saved = commit_guided(db, task, DESIGN_ID, now, monkeypatch)
    graded = evaluation_response()
    run_evaluation_job(db, saved['job_id'], evaluation_model(graded))
    assert len(question_history(db, question)['attempts']) == 1
    history = client.get(f'/questions/{question}/history')
    assert history.status_code == 200 and '用户独有答案' not in history.text and '私有讲解' not in history.text
    timeline = activity_timeline(db, local_date(now))
    record = timeline['attempts'][0]
    assert timeline['activity_units'] == len(timeline['attempts']) == 1
    assert record['theory_design']['parts'][0]['answer_text'] == '  用户独有答案🙂  '
    reflection = reflection_context(db, local_date(now))
    assert reflection['records'][0]['theory_design']['parts'][0]['question'] == '第一个小问'
    assert '私有讲解' not in str(reflection) and not reflection['wrong_answers']
    assert len(learning_search(db, '用户独有答案', 'record', 1)['items']) == 1
    assert learning_search(db, '私有讲解', 'record', 1)['items'] == []
    search = client.get('/search', params={'q': '用户独有备注', 'scope': 'record'})
    assert search.status_code == 200 and '用户独有答案' not in search.text
    reveal = client.post(f'/api/tasks/{task}/saved-answer', params={'attempt_id': identity}, headers=HEADERS)
    assert reveal.headers['cache-control'] == 'no-store'
    assert reveal.json()['theory_design']['parts'] == record['theory_design']['parts']
    assert reveal.json()['theory_design']['part_feedback'] == graded['parts']
    assert '私有讲解' not in reveal.text
    assert db.execute('SELECT COUNT(*) FROM answer_exposure WHERE attempt_id=?', (identity,)).fetchone()[0] == 1
    assert db.execute('SELECT COUNT(*) FROM valid_review_pass').fetchone()[0] == 1
    assert schedule_states(db, now=datetime.now(UTC))[round_id]['streak_count'] == 1

    root = tmp_path / 'archive-source'
    backup_dir = root / 'backups'
    backup_dir.mkdir(parents=True)
    archive = export_learning_data(db, backup_dir / 'learning-export-guided.zip', root / 'media')
    assert backup_status(db, root)['records'] == 'same_counts'
    # Reading a note adds exposure without changing the attempt or pass count.
    client.post(f'/api/tasks/{task}/saved-answer', params={'attempt_id': identity, 'note_only': True}, headers=HEADERS)
    assert backup_status(db, root)['records'] == 'new_records'
    restored = tmp_path / 'restored-evidence'
    restore_backup(archive, restored)
    with closing(connect_database(restored / 'learning.db')) as reopened:
        restored_record = activity_timeline(reopened, local_date(now))['attempts'][0]
        assert restored_record['theory_design'] == record['theory_design']
        assert reopened.execute('SELECT COUNT(*) FROM answer_exposure WHERE attempt_id=?', (identity,)).fetchone()[0] == 1
        assert reopened.execute('SELECT COUNT(*) FROM valid_review_pass').fetchone()[0] == 1


def test_partial_reflection_records_unable_as_local_evidence_and_review_reuses_the_guided_task(database, monkeypatch):
    task, _, digest, _ = prepared_design(database, day=NOW.date(), coverage='partial')
    question, basis = context(database, task)
    round_id = enter_review(database, question, basis, 'manual', NOW - timedelta(days=3))
    database.commit()
    start_guided(database, task, digest, NOW)
    before = database.execute('SELECT COUNT(*) FROM model_job').fetchone()[0]
    reused = start_review_task(database, question, NOW.date(), 'continue-guided-review')
    assert reused == {'task_id': task, 'created': False}
    assert database.execute('SELECT COUNT(*) FROM model_job').fetchone()[0] == before
    assert next(item for item in review_suggestions(database, now=NOW) if item['review_round_id'] == round_id
                )['action_url'] == f'/practice/{task}'
    when = NOW + timedelta(minutes=1)
    saved = commit_guided(database, task, DESIGN_ID, when, monkeypatch, progress=answers(second_state='unable'))
    adopt_theory_evaluation(database, saved['attempt_id'], 'needs_review', when, corrected_by_user=True)
    record = reflection_context(database, local_date(when))
    assert record['activity_units'] == 1 and record['wrong_answers'] == []
    assert record['records'][0]['theory_design']['parts'][1]['state'] == 'unable'
    assert record['records'][0]['assessment_status'].startswith('局部练习')
    assert get_active_round(database, question)['id'] == round_id


def test_ten_days_with_legacy_and_guided_practice_keep_daily_free_and_fsrs_policies(database, monkeypatch):
    first, other, digest, _ = prepared_design(database, day=NOW.date())
    question, _ = context(database, first)
    other_question, _ = context(database, other)
    initial = start_guided(database, first, digest, NOW)
    submitted = commit_guided(database, first, DESIGN_ID, NOW + timedelta(minutes=1), monkeypatch)
    adopt_theory_evaluation(database, initial, 'aligned', NOW + timedelta(minutes=2), corrected_by_user=True)
    assert submitted['attempt_id'] == initial
    round_id = get_active_round(database, question)['id']
    assert not database.execute('SELECT 1 FROM valid_review_pass').fetchone()
    for index in range(10):
        at = NOW + timedelta(days=index)
        plan = ensure_daily_plan(database, local_date(at), f'day-{index}')['plan_id']
        if index == 0:
            database.execute("UPDATE task SET origin='free_practice' WHERE id=?", (other,))
            free_task = other
            database.commit()
        else:
            free_task = add_tasks(database, plan, [other_question], 'free_practice',
                                  f'allocate-free-{index}')['created_task_ids'][0]
        start_attempt(database, free_task, 'free_practice', at)
        submit_theory(database, Submission(free_task, f'free-{index}', at, 'free_practice', answer_text='旧问法原文'))
        if index not in {1, 2, 6, 9}:
            continue
        review_task = start_review_task(database, question, local_date(at), f'review-{index}')['task_id']
        if index == 2:
            attempt = start_attempt(database, review_task, 'review', at)
            submit_theory(database, Submission(review_task, f'review-answer-{index}', at, 'review', answer_text='旧复习原文'))
        else:
            design = 'fixture-design-' + review_task
            digest = store_design(database, review_task, coverage='partial' if index == 6 else 'full')
            attempt = start_guided(database, review_task, digest, at, design, 'review')
            if index == 1:
                reveal_design_help(database, review_task, design, 'p1', 'clarification', at)
            commit_guided(database, review_task, design, at, monkeypatch, key=f'guided-{index}')
        adopt_theory_evaluation(database, attempt, 'needs_review' if index == 6 else 'aligned', at,
                                corrected_by_user=True)
    end = NOW + timedelta(days=9, seconds=30)
    snapshot = schedule_states(database, now=end)[round_id]
    assert snapshot['phase'] == 'consolidating'  # The local practice on day 6 still counts in the last actual gap.
    assert snapshot['streak_count'] == 3 and snapshot['last_gap_days'] == 3
    assert database.execute('SELECT COUNT(*) FROM valid_review_pass WHERE review_round_id=?', (round_id,)).fetchone()[0] == 3
    first_day, last_day = NOW.date(), end.date()
    assert sum(value['total'] for value in activity_counts(database, first_day, last_day, 'daily').values()) == 1
    assert sum(value['total'] for value in activity_counts(database, first_day, last_day, 'free_practice').values()) == 10
    assert sum(value['total'] for value in activity_counts(database, first_day, last_day, 'review').values()) == 4


def test_partial_whole_unable_preserves_an_existing_different_review_basis(database, monkeypatch):
    task, _, digest, _ = prepared_design(database, day=NOW.date(), coverage='partial')
    question, _ = context(database, task)
    current = new_version(database, question)
    basis = database.execute('SELECT review_basis_id FROM question_version WHERE id=?', (current,)).fetchone()[0]
    round_id = enter_review(database, question, basis, 'manual', NOW - timedelta(days=1))
    database.commit()
    start_guided(database, task, digest, NOW)
    data = answers(second_state='unable')
    data['answers'][0].update(state='unable', answer_text='')
    monkeypatch.setattr('app.learning.theory_design_submission.datetime', SimpleNamespace(now=lambda _: NOW))
    with pytest.raises(PracticeError, match='局部练习不能替换'):
        submit_design_progress(database, task, DESIGN_ID, 1, data, 'replace-basis', mastery_level='unknown',
                               review_choice='use_current', expected_review_round_id=round_id)
    result = submit_design_progress(database, task, DESIGN_ID, 1, data, 'preserve-basis', mastery_level='unknown')
    assert result['explicit_unable'] and result['review_round_id'] is None
    assert get_active_round(database, question)['id'] == round_id
    assert database.execute('SELECT COUNT(*) FROM review_round').fetchone()[0] == 1


def test_mixed_guided_and_original_passes_graduate_and_full_unable_returns_to_consolidation(database, monkeypatch):
    task, _, digest, _ = prepared_design(database, day=NOW.date())
    question, basis = context(database, task)
    round_id = enter_review(database, question, basis, 'manual', NOW)
    database.commit()
    for day in (1, 4, 11, 12, 14):
        at = NOW + timedelta(days=day)
        if day == 1:
            review_task, design = task, DESIGN_ID
        else:
            review_task = start_review_task(database, question, local_date(at), f'maintenance-{day}')['task_id']
            design = 'fixture-design-' + review_task
        if day == 4:
            identity = start_attempt(database, review_task, 'review', at)
            submit_theory(database, Submission(review_task, 'legacy-review', at, 'review', answer_text='原题回答'))
        else:
            if day != 1:
                digest = store_design(database, review_task, coverage='partial' if day == 12 else 'full')
            identity = start_guided(database, review_task, digest, at, design, 'review')
            if day == 14:
                monkeypatch.setattr('app.learning.theory_design_submission.datetime', SimpleNamespace(now=lambda _, stamp=at: stamp))
                data = answers(second_state='unable')
                data['answers'][0].update(state='unable', answer_text='')
                submit_design_progress(database, review_task, design, 1, data, 'maintenance-unable', mastery_level='unknown')
                break
            commit_guided(database, review_task, design, at, monkeypatch, key=f'maintenance-submit-{day}')
        adopt_theory_evaluation(database, identity, 'needs_review' if day == 12 else 'aligned', at,
                                corrected_by_user=True)
        if day in {11, 12}:
            state = schedule_states(database, now=at)[round_id]
            assert state['phase'] == 'maintenance' and state['streak_count'] == 3 and state['last_gap_days'] == 7
    state = schedule_states(database, now=NOW + timedelta(days=15))[round_id]
    assert state['phase'] == 'consolidating' and state['streak_count'] == 0
    assert state['latest_result'] == 'failure'
    assert database.execute('SELECT COUNT(*) FROM valid_review_pass').fetchone()[0] == 3


def test_assessment_disabled_keeps_guided_help_progress_and_manual_feedback(tmp_path):
    root = tmp_path / 'app-data'
    root.mkdir()
    with closing(connect_database(root / 'learning.db')) as db:
        initialize_database(db)
        task, _, digest, _ = prepared_design(db)
        start_guided(db, task, digest, datetime.now(UTC))
        disable(db, 'assessment')
    base = f'/api/tasks/{task}/theory-design'
    with TestClient(app) as client:
        assert client.get(base).json()['public']['parts'][0]['question'] == '第一个小问'
        help_response = client.post(base + '/help', headers=HEADERS,
                                    json={'design_id': DESIGN_ID, 'part_key': 'p1', 'kind': 'clarification'})
        assert help_response.json()['kind'] == 'clarification'
        body = {'design_id': DESIGN_ID, 'expected_revision': 1, **answers()}
        draft = client.put(base + '/draft', headers={**HEADERS, 'Idempotency-Key': 'no-assessment-draft'}, json=body)
        assert draft.status_code == 200 and draft.json()['revision'] == 2
        body['expected_revision'] = 2
        saved = client.post(base + '/submit', headers={**HEADERS, 'Idempotency-Key': 'no-assessment-final'}, json=body)
        assert saved.status_code == 200, saved.text
        result = saved.json()
        page = client.get(f'/practice/{task}')
        assert 'id="run-evaluation"' not in page.text and 'id="correct-evaluation"' in page.text
        unavailable = client.post(f"/api/model-jobs/{result['job_id']}/run", headers=HEADERS)
        assert unavailable.status_code == 404
        edited = client.post(f"/api/attempts/{result['attempt_id']}/evaluation",
                             headers={**HEADERS, 'Idempotency-Key': 'no-assessment-manual'},
                             json={'verdict': 'aligned', 'expected_adoption': None})
        assert edited.status_code == 200
        revealed = client.post(f'/api/tasks/{task}/saved-answer', headers=HEADERS)
        assert revealed.json()['theory_design']['parts'][0]['answer_text'] == answers()['answers'][0]['answer_text']
