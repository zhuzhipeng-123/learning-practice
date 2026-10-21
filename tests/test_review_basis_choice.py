from datetime import UTC, date, datetime

import pytest
from fastapi.testclient import TestClient

from app.core.idempotency import IdempotencyConflictError
from app.domain import QuestionDraft, Submission
from app.learning.dashboard import heatmap
from app.learning.practice import (
    PracticeError,
    add_theory_to_review,
    start_attempt,
    submit_code,
    submit_unable,
)
from app.learning.review import enter_review
from app.learning.review_tasks import start_review_task
from app.learning.sync import publish_snapshot
from app.learning.task_allocation import add_tasks
from app.main import app
from app.storage.database import connect_database
from tests.helpers import add_source
from tests.test_practice_review import make_plan

NOW = datetime(2026, 9, 11, 8, tzinfo=UTC)


def changed_task(database, kind, prior_pass=False):
    source_id = f'source-{kind}'
    if not database.execute('SELECT 1 FROM source WHERE id=?', (source_id,)).fetchone():
        add_source(database, source_id)
        database.execute('UPDATE source SET question_type=? WHERE id=?', (kind, source_id))
    initial = QuestionDraft(source_id=source_id, document_id=f'document-{source_id}',
                            question_type=kind, source_kind='feishu',
                            main_anchor_block_id=f'anchor-{kind}',
                            prompt_block_ids=(f'anchor-{kind}',),
                            reference_block_ids=(f'reference-{kind}',),
                            category_path='category', prompt=f'{kind} initial prompt',
                            reference_text=f'{kind} initial reference', material_status='complete')
    publish_snapshot(database, source_id, '1', '1',
                     [{'block_id': f'anchor-{kind}', 'children': []}], [initial], 'v1')
    question = database.execute('SELECT id FROM question WHERE question_type=?', (kind,)).fetchone()[0]
    first_task = make_plan(database, kind)
    start_attempt(database, first_task['id'], 'daily', NOW)
    first = Submission(first_task['id'], 'first-unable', NOW, 'daily',
                       code_self_result='cannot_solve' if kind == 'code' else None,
                       mastery_level='unknown')
    saved = submit_code(database, first) if kind == 'code' else submit_unable(database, first)
    if prior_pass:
        review_task = start_review_task(database, question, date(2026, 9, 11), 'old-review')['task_id']
        start_attempt(database, review_task, 'review', NOW)
        submit_code(database, Submission(review_task, 'old-pass', NOW, 'review',
                                         code_self_result='can_solve'))
    draft = QuestionDraft(source_id=f'source-{kind}', document_id=f'document-source-{kind}',
                          question_type=kind, source_kind='feishu',
                          main_anchor_block_id=f'anchor-{kind}',
                          prompt_block_ids=(f'anchor-{kind}',),
                          reference_block_ids=(f'reference-{kind}',),
                          category_path='category', prompt=f'{kind} changed prompt',
                          reference_text=f'{kind} changed reference', material_status='complete')
    publish_snapshot(database, f'source-{kind}', '2', '2',
                     [{'block_id': f'anchor-{kind}', 'children': []}], [draft], 'v1')
    newer = add_tasks(database, first_task['plan_id'], [question], 'review', 'new-task')
    task_id = newer['created_task_ids'][0]
    start_attempt(database, task_id, 'review', NOW)
    return question, task_id, saved['review_round_id']


@pytest.mark.parametrize('kind', ['code', 'theory'])
@pytest.mark.parametrize('choice', ['keep_existing', 'use_current'])
def test_unable_conflict_choice_completes_without_changing_history(database, monkeypatch, kind, choice):
    monkeypatch.setattr('app.learning.practice.local_today', lambda: date(2026, 9, 11))
    question, task_id, old_round = changed_task(database, kind)
    submission = Submission(task_id, 'chosen-unable', NOW, 'review',
                            code_self_result='cannot_solve' if kind == 'code' else None,
                            mastery_level='vague', review_choice=choice,
                            expected_review_round_id=old_round)
    save = submit_code if kind == 'code' else submit_unable
    result = save(database, submission)
    assert result['task_completed'] is True
    assert save(database, submission) == result
    attempt = database.execute('SELECT * FROM attempt WHERE task_id=?', (task_id,)).fetchone()
    assert attempt['submitted_at'] and attempt['question_version_id'] == database.execute(
        'SELECT question_version_id FROM task WHERE id=?', (task_id,)).fetchone()[0]
    assert database.execute('SELECT level FROM mastery_assessment WHERE attempt_id=?',
                            (attempt['id'],)).fetchone()[0] == 'vague'
    old = database.execute('SELECT * FROM review_round WHERE id=?', (old_round,)).fetchone()
    if choice == 'keep_existing':
        assert old['status'] == 'active'
        assert attempt['review_round_id'] is None
        assert result['review_round_id'] is None
    else:
        assert old['status'] == 'ended' and old['end_reason'] == 'version_replaced'
        assert attempt['review_round_id'] == result['review_round_id'] != old_round
    assert database.execute('SELECT COUNT(*) FROM attempt WHERE submitted_at IS NOT NULL').fetchone()[0] == 2
    assert heatmap(database, NOW.date())['activities'] == 2
    assert start_review_task(database, question, date(2026, 9, 11), 'resume-review')['task_id']
    with pytest.raises(IdempotencyConflictError):
        save(database, Submission(task_id, 'chosen-unable', NOW, 'review',
                                  code_self_result=submission.code_self_result,
                                  mastery_level='vague', review_choice='use_current'
                                  if choice == 'keep_existing' else 'keep_existing',
                                  expected_review_round_id=old_round))


def test_stale_choice_rejected_without_partial_submission(database, monkeypatch):
    monkeypatch.setattr('app.learning.practice.local_today', lambda: date(2026, 9, 11))
    _, task_id, old_round = changed_task(database, 'code')
    with pytest.raises(PracticeError):
        submit_code(database, Submission(task_id, 'stale', NOW, 'review',
                    code_self_result='cannot_solve', mastery_level='unknown',
                    review_choice='use_current', expected_review_round_id='different-round'))
    assert database.execute('SELECT submitted_at FROM attempt WHERE task_id=?', (task_id,)).fetchone()[0] is None
    assert database.execute('SELECT status FROM review_round WHERE id=?', (old_round,)).fetchone()[0] == 'active'

    question = database.execute('SELECT question_id FROM task WHERE id=?', (task_id,)).fetchone()[0]
    current = database.execute('SELECT v.review_basis_id FROM task t JOIN question_version v '
                               'ON v.id=t.question_version_id WHERE t.id=?', (task_id,)).fetchone()[0]
    newer_round = enter_review(database, question, current, 'other_tab', NOW)
    assert newer_round != old_round
    with pytest.raises(PracticeError, match='其他页面变化'):
        submit_code(database, Submission(task_id, 'stale-real', NOW, 'review',
                    code_self_result='cannot_solve', mastery_level='unknown',
                    review_choice='keep_existing', expected_review_round_id=old_round))
    assert database.execute('SELECT submitted_at FROM attempt WHERE task_id=?', (task_id,)).fetchone()[0] is None


@pytest.mark.parametrize('choice', ['keep_existing', 'use_current'])
def test_conflict_choice_preserves_old_valid_pass(database, monkeypatch, choice):
    monkeypatch.setattr('app.learning.practice.local_today', lambda: date(2026, 9, 11))
    _, task_id, old_round = changed_task(database, 'code', prior_pass=True)
    before = database.execute('SELECT attempt_id FROM valid_review_pass WHERE review_round_id=?',
                              (old_round,)).fetchone()[0]
    submission = Submission(task_id, 'after-pass', NOW, 'review', code_self_result='cannot_solve',
                            mastery_level='partial', review_choice=choice,
                            expected_review_round_id=old_round)
    result = submit_code(database, submission)
    assert database.execute('SELECT attempt_id FROM valid_review_pass WHERE review_round_id=?',
                            (old_round,)).fetchone()[0] == before
    assert database.execute('SELECT COUNT(*) FROM valid_review_pass').fetchone()[0] == 1
    if choice == 'use_current':
        assert database.execute('SELECT COUNT(*) FROM valid_review_pass WHERE review_round_id=?',
                                (result['review_round_id'],)).fetchone()[0] == 0


@pytest.mark.parametrize('kind', ['code', 'theory'])
def test_conflict_choice_is_reachable_from_practice_page_and_api(monkeypatch, kind):
    monkeypatch.setattr('app.learning.practice.local_today', lambda: date(2026, 9, 11))
    with TestClient(app) as client, connect_database(app.state.database_path) as database:
        question, task_id, old_round = changed_task(database, kind)
        page = client.get(f'/practice/{task_id}')
        assert page.status_code == 200
        assert 'id="review-basis-choice"' in page.text
        assert 'value="keep_existing"' in page.text and 'value="use_current"' in page.text
        url = f'/api/tasks/{task_id}/code-submit' if kind == 'code' else f'/api/tasks/{task_id}/unable-submit'
        body = {'entry_mode': 'web', 'submitted_at': NOW.isoformat(), 'mastery_level': 'unknown'}
        if kind == 'code':
            body['code_self_result'] = 'cannot_solve'
        headers = {'X-Requested-With': 'learning-practice', 'Idempotency-Key': 'http-unable'}
        rejected = client.post(url, headers=headers, json=body)
        assert rejected.status_code == 409
        assert database.execute('SELECT submitted_at FROM attempt WHERE task_id=?', (task_id,)).fetchone()[0] is None
        chosen = body | {'review_choice': 'keep_existing', 'expected_review_round_id': old_round}
        accepted = client.post(url, headers=headers, json=chosen)
        assert accepted.status_code == 200, accepted.text
        assert client.post(url, headers=headers, json=chosen).json() == accepted.json()
        assert database.execute('SELECT status FROM task WHERE id=?', (task_id,)).fetchone()[0] == 'completed'
        if kind == 'theory':
            assert 'id="review-basis-choice"' in client.get(f'/practice/{task_id}').text
            review_url = f'/api/questions/{question}/review'
            review_body = {'entered_by': 'explicit_click', 'happened_at': NOW.isoformat(),
                           'task_id': task_id, 'review_choice': 'use_current',
                           'expected_review_round_id': old_round}
            review_headers = headers | {'Idempotency-Key': 'http-review-choice'}
            first = client.post(review_url, headers=review_headers, json=review_body)
            assert first.status_code == 200, first.text
            assert client.post(review_url, headers=review_headers, json=review_body).json() == first.json()
            assert first.json()['review_round_id'] != old_round


@pytest.mark.parametrize('choice', ['keep_existing', 'use_current'])
def test_theory_review_button_resolves_conflict_idempotently(database, choice):
    question, task_id, old_round = changed_task(database, 'theory')
    version = database.execute('SELECT question_version_id FROM task WHERE id=?', (task_id,)).fetchone()[0]
    result = add_theory_to_review(database, question, 'explicit_click', NOW, version,
                                  choice, old_round, 'review-button')
    assert add_theory_to_review(database, question, 'explicit_click', NOW, version,
                                choice, old_round, 'review-button') == result
    active = database.execute("SELECT id FROM review_round WHERE status='active'").fetchone()[0]
    assert active == (old_round if choice == 'keep_existing' else result)
    if choice == 'use_current':
        enter_review(database, question, database.execute('SELECT review_basis_id FROM review_round '
                     'WHERE id=?', (old_round,)).fetchone()[0], 'later_decision', NOW)
        assert add_theory_to_review(database, question, 'explicit_click', NOW, version,
                                    choice, old_round, 'review-button') == result
        assert database.execute("SELECT id FROM review_round WHERE status='active'").fetchone()[0] != result
    with pytest.raises(IdempotencyConflictError):
        add_theory_to_review(database, question, 'explicit_click', NOW, version,
                             'use_current' if choice == 'keep_existing' else 'keep_existing',
                             old_round, 'review-button')
