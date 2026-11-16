import json
from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace

import pytest

from app.core.llm_config import freeze_request, save_module_config
from app.core.model_jobs import ModelJobError
from app.learning.practice import PracticeError, correct_theory_evaluation, start_attempt
from app.learning.reference_corrections import save_correction
from app.learning.review import enter_review, independent_pass_eligible
from app.learning.review_schedule import schedule_states
from app.learning.theory_design_evidence import GUIDED_RUBRIC
from app.learning.theory_design_submission import submit_design_progress
from app.plugins.assessment.evaluation_jobs import create_reevaluation_job, run_evaluation_job
from app.plugins.review.suggestions import review_suggestions
from tests.learning_fixtures import NOW, new_version
from tests.theory_design_fixtures import (
    DESIGN_ID,
    evaluation_model,
    evaluation_response,
    prepared_design,
)


def open_exercise(db, coverage='full'):
    task, _, digest, _ = prepared_design(db, day=NOW.date(), coverage=coverage)
    question, basis, version = db.execute(
        'SELECT t.question_id,v.review_basis_id,v.id FROM task t '
        'JOIN question_version v ON v.id=t.question_version_id WHERE t.id=?', (task,),
    ).fetchone()
    round_id = enter_review(db, question, basis, 'manual', NOW - timedelta(days=1))
    db.commit()
    start_attempt(db, task, 'daily', NOW, presentation='guided', design_id=DESIGN_ID, output_hash=digest)
    return task, round_id, version


def save_answer(db, task, monkeypatch, states=('answered', 'answered')):
    submitted_at = NOW + timedelta(minutes=1)
    monkeypatch.setattr('app.learning.theory_design_submission.datetime', SimpleNamespace(now=lambda _: submitted_at))
    answers = [{'part_key': f'p{index}', 'state': state,
                'answer_text': f'  用户原文 {index}🙂\n保留空白  ' if state == 'answered' else ''}
               for index, state in enumerate(states, 1)]
    return submit_design_progress(db, task, DESIGN_ID, 1, {'answers': answers, 'note': ' 个人备注 '},
                                  'guided-evaluation', mastery_level='unknown' if 'answered' not in states else None)


def _adopted(database):
    return database.execute('SELECT * FROM evaluation WHERE adopted=1').fetchone()


def _assert_projection(db, round_id, count, outcome):
    now = NOW + timedelta(days=2)
    state = schedule_states(db, now=now)[round_id]
    suggestion = next(row for row in review_suggestions(db, now=now) if row['review_round_id'] == round_id)
    assert state['latest_result'] == outcome
    assert state['streak_count'] == suggestion['valid_date_count'] == count
    assert suggestion['needs_reinforcement'] == (outcome == 'failure')
    assert db.execute('SELECT COUNT(*) FROM valid_review_pass').fetchone()[0] == count
    assert (state['card']['last_review'] is not None) == (outcome == 'failure' or count > 0)


def test_guided_evaluation_freezes_original_source_and_real_questions_with_custom_prompt(database, monkeypatch):
    task, round_id, version = open_exercise(database)
    result = save_answer(database, task, monkeypatch)
    save_module_config(database, 'theory_evaluation', 'local-model', '用户自定义评价规则', 2300)
    seen = []
    stored = run_evaluation_job(database, result['job_id'], evaluation_model(evaluation_response(), seen))
    system, user = (message['content'] for message in seen[0])
    value = json.loads(user)
    assert '用户自定义评价规则' in system and '分题评价格式 1' in system
    assert value['theory_design_format'] == 1
    assert value['theory_design']['question_version_id'] == version
    prompt, reference = database.execute('SELECT prompt,reference_text FROM question_version WHERE id=?', (version,)).fetchone()
    assert value['question'] == prompt and value['reference'] == reference and value['reference_verification']['verified']
    assert value['theory_design']['shared_context'] == '共享背景'
    assert value['theory_design']['parts'][0] == {'part_key': 'p1', 'question': '第一个小问'}
    assert value['user_answer'][0] == {'part_key': 'p1', 'state': 'answered', 'answer_text': '  用户原文 1🙂\n保留空白  '}
    assert all(secret not in user for secret in ('私有讲解', '私有提示', '纯题意澄清', '个人备注'))
    current = _adopted(database)
    assert current['id'] == stored and current['rubric_version'] == GUIDED_RUBRIC
    assert json.loads(current['raw_json'])['parts'] == evaluation_response()['parts']
    _assert_projection(database, round_id, 1, 'success')

    question = database.execute('SELECT question_id FROM task WHERE id=?', (task,)).fetchone()[0]
    new_version_id = new_version(database, question)
    old_correction = save_correction(database, version, '冻结原题版本的人工参考校正', ['https://example.test/frozen'])
    save_correction(database, new_version_id, '新版本上的人工参考校正', ['https://example.test/current'])
    retry = create_reevaluation_job(database, result['attempt_id'], 'reevaluate-with-version-correction')
    run_evaluation_job(database, retry, evaluation_model(evaluation_response(), seen))
    reevaluated = json.loads(seen[1][1]['content'])
    assert reevaluated['reference_correction'] == old_correction
    assert old_correction['id'] in reevaluated['reference_ids']
    assert reevaluated['theory_design'] == value['theory_design']


def test_inconsistent_outputs_keep_adopted_evaluation_and_frozen_retry(database, monkeypatch):
    task, round_id, _ = open_exercise(database)
    result = save_answer(database, task, monkeypatch)
    original = run_evaluation_job(database, result['job_id'], evaluation_model(evaluation_response()))
    job = create_reevaluation_job(database, result['attempt_id'], 'verify-structured-retry')
    stored = tuple(database.execute('SELECT input_json,config_json,prompt_hash FROM model_request WHERE job_id=?',
                                    (job,)).fetchone())
    save_module_config(database, 'theory_evaluation', 'other-model', '后来更新的评价规则', 1024)
    invalid = []
    missing = evaluation_response()
    missing['parts'].pop()
    invalid.append(missing)
    for change in ({'part_key': 'p3'}, {'part_key': 'p2'}, {'verdict': 'needs_review'},
                   {'answer_state': 'unable'}, {'evidence_refs': ['fabricated-source']}):
        candidate = evaluation_response()
        candidate['parts'][0].update(change)
        invalid.append(candidate)
    for rejected in invalid:
        with pytest.raises(ModelJobError):
            run_evaluation_job(database, job, evaluation_model(rejected))
        assert _adopted(database)['id'] == original
        assert database.execute('SELECT COUNT(*) FROM evaluation').fetchone()[0] == 1
        replayed = database.execute('SELECT input_json,config_json,prompt_hash,response_text FROM model_request WHERE job_id=?',
                                    (job,)).fetchone()
        assert tuple(replayed)[:3] == stored and json.loads(replayed['response_text']) == rejected
    latest = run_evaluation_job(database, job, evaluation_model(evaluation_response()))
    assert latest != original and _adopted(database)['id'] == latest
    _assert_projection(database, round_id, 1, 'success')


def test_manual_adoption_and_late_model_use_the_same_partial_gate(database, monkeypatch):
    task, round_id, _ = open_exercise(database, 'partial')
    data = {'answers': [{'part_key': key, 'state': 'answered', 'answer_text': '局部答文'}
                        for key in ('p1', 'p2')], 'note': ''}
    with pytest.raises(PracticeError, match='覆盖整题'):
        submit_design_progress(database, task, DESIGN_ID, 1, data, 'partial-proficient', mastery_level='proficient')
    assert database.execute('SELECT revision FROM theory_attempt_state').fetchone()[0] == 1
    result = save_answer(database, task, monkeypatch)
    key = result['attempt_id']
    manual = []
    with pytest.raises(ModelJobError, match='覆盖不足'):
        run_evaluation_job(database, result['job_id'], evaluation_model(evaluation_response()))
    outcome = evaluation_response('needs_review')
    evaluation = run_evaluation_job(database, result['job_id'], evaluation_model(outcome, on_call=lambda: manual.append(
        correct_theory_evaluation(database, key, 'aligned', 'manual-during-model', None)['evaluation_id'])))
    assert evaluation != manual[0] and _adopted(database)['id'] == manual[0]
    assert not independent_pass_eligible(database, database.execute('SELECT * FROM attempt WHERE id=?', (key,)).fetchone())
    _assert_projection(database, round_id, 0, 'partial')


def test_guided_attempt_with_preexisting_unmarked_request_runs_legacy_format(database, monkeypatch):
    task, round_id, version = open_exercise(database)
    result = save_answer(database, task, monkeypatch)
    job = result['job_id']
    prompt, reference = database.execute('SELECT prompt,reference_text FROM question_version WHERE id=?', (version,)).fetchone()
    saved = freeze_request(database, job, 'theory_evaluation',
                           {'question': prompt, 'reference': reference, 'reference_ids': [], 'user_answer': '旧版已冻结内容'})
    database.commit()
    legacy = evaluation_response()
    del legacy['parts']
    del legacy['reference_status']
    seen = []
    run_evaluation_job(database, job, evaluation_model(legacy, seen))
    assert seen[0][1]['content'] == saved['input_json']
    assert seen[0][0]['content'] == json.loads(saved['config_json'])['system_prompt']
    assert _adopted(database)['rubric_version'] == 'v1'
    _assert_projection(database, round_id, 0, 'pending')
    retry = create_reevaluation_job(database, result['attempt_id'], 'evaluate-actual-wording')
    run_evaluation_job(database, retry, evaluation_model(evaluation_response()))
    _assert_projection(database, round_id, 1, 'success')


@pytest.mark.parametrize('coverage,states,verdict,verified,expected', [
    ('full', ('answered', 'answered'), 'needs_review', True, 'failure'),
    ('partial', ('answered', 'answered'), 'needs_review', True, 'partial'),
    ('full', ('answered', 'unable'), 'aligned', True, 'partial'),
    ('full', ('unable', 'unable'), None, True, 'failure'),
    ('partial', ('unable', 'unable'), None, True, 'partial'),
    ('full', ('answered', 'answered'), 'needs_review', False, 'reference'),
    ('full', ('answered', 'answered'), 'unable_to_assess', False, 'reference'),
])
def test_guided_success_and_failure_have_separate_eligibility(database, monkeypatch, coverage, states, verdict, verified,
                                                            expected):
    task, round_id, version = open_exercise(database, coverage)
    if not verified:
        from app.learning.reference_state import save_verification
        database.execute('DELETE FROM reference_verification WHERE version_id=?', (version,))
        save_verification(database, version, False, NOW.isoformat())
        database.commit()
    saved = save_answer(database, task, monkeypatch, states)
    if verdict == 'unable_to_assess':
        judged = evaluation_response(verdict, states=states, reference_status='insufficient')
        forged = deepcopy(judged)
        forged['reference_status'] = 'sufficient'
        with pytest.raises(ModelJobError, match='参考充分性'):
            run_evaluation_job(database, saved['job_id'], evaluation_model(forged))
        run_evaluation_job(database, saved['job_id'], evaluation_model(judged))
    elif verdict and verified and verdict == 'needs_review':
        run_evaluation_job(database, saved['job_id'], evaluation_model(evaluation_response(verdict, states=states)))
    elif verdict:
        correct_theory_evaluation(database, saved['attempt_id'], verdict, 'manual-qualification', None)
    _assert_projection(database, round_id, 0, expected)
