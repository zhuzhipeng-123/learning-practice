import copy

import pytest

from app.learning.theory_design_answers import MAX_ANSWER_LENGTH, validate_progress
from app.learning.theory_design_contract import (
    TheoryDesignError,
    review_candidate,
    validate_candidate,
)


def _part(key, question):
    return {'key': key, 'question': question, 'source_points': ['可恢复错误'],
            'evidence_refs': ['frozen-reference'], 'clarification': '仅解释题意',
            'hint': '给出提示', 'explanation': '完整讲解内容'}


def _candidate(action='split'):
    parts = [_part('p1', '什么情况下需要重试？')]
    if action == 'split':
        parts.append(_part('p2', '如何控制重试次数？'))
    return {'format_version': 1, 'action': action, 'shared_context': '', 'scope_note': '',
            'claimed_coverage': 'full', 'parts': parts, 'issues': []}


def _check(key, **overrides):
    return {'part_key': key, 'clarity': 'pass', 'question_answer_match': 'pass',
            'source_support': 'pass', 'factual_consistency': 'pass', 'no_answer_leak': 'pass',
            'clarification_safe': 'pass', 'issues': [], **overrides}


def _review(*keys, **overrides):
    return {'format_version': 1, 'coverage': 'full', 'uncovered_points': [],
            'group_issues': [], 'parts': [_check(key) for key in keys], **overrides}


def _validate(payload):
    return validate_candidate(payload, original_question='什么情况下需要重试？',
                              reference_ids={'frozen-reference'})


@pytest.mark.parametrize('action,count', [('keep', 1), ('clarify', 1), ('split', 2)])
def test_reviewed_question_only_exposes_learner_visible_fields(action, count):
    candidate = _validate(_candidate(action))
    keys = [part.key for part in candidate.parts]
    reviewed = review_candidate(candidate, _review(*reversed(keys)))
    assert len(reviewed.public['parts']) == count
    assert [part['key'] for part in reviewed.public['parts']] == keys
    assert set(reviewed.public['parts'][0]) == {'key', 'question'}
    assert '完整讲解内容' not in str(reviewed.public)
    assert reviewed.private['parts'][0]['explanation'] == '完整讲解内容'
    changed = _candidate(action)
    changed['parts'][0]['explanation'] += '。'
    assert reviewed.output_hash != review_candidate(_validate(changed), _review(*keys)).output_hash


@pytest.mark.parametrize('field,value', [
    ('format_version', True), ('format_version', '1'), ('format_version', 2),
    ('unexpected', 'extra'), ('action', 'rewrite'), ('shared_context', 24),
])
def test_candidate_rejects_wrong_version_types_and_unknown_fields(field, value):
    with pytest.raises(ValueError):
        _validate({**_candidate(), field: value})


@pytest.mark.parametrize('change', [
    {'explanation': '  '}, {'explanation': '字' * 6001}, {'question': '  '},
    {'hint': None}, {'evidence_refs': ['different-version-reference']},
    {'key': 'p3'}, {'question': '什么情况下需要重试？  '},
])
def test_invalid_part_is_never_published(change):
    candidate = _candidate()
    candidate['parts'][1].update(change)
    with pytest.raises(ValueError):
        _validate(candidate)


def test_keep_preserves_exact_wording_and_part_limit_rejects_extra_parts():
    candidate = _candidate('keep')
    candidate['parts'][0]['question'] = '换一个问题'
    with pytest.raises(TheoryDesignError, match='原题内容'):
        _validate(candidate)
    candidate = _candidate()
    candidate['parts'] = [_part(f'p{i}', f'问题 {i}') for i in range(1, 10)]
    with pytest.raises(ValueError):
        _validate(candidate)


def test_bare_chinese_topic_needs_wording_but_a_clear_question_can_be_kept():
    keep = {**_candidate('keep'), 'parts': []}
    with pytest.raises(TheoryDesignError, match='没有明确作答任务'):
        validate_candidate(keep, original_question='各种注意力头', reference_ids=set(), text_only=True)
    assert validate_candidate(keep, original_question='各种注意力头各有什么特点',
                              reference_ids=set(), text_only=True).action == 'keep'


def test_mixed_text_can_support_splitting_without_claiming_full_coverage():
    candidate = _candidate()
    candidate.update(scope_note='仅覆盖文字中的重试条件和次数', claimed_coverage='partial')
    validated = validate_candidate(candidate, original_question='重试策略',
                                   reference_ids={'frozen-reference'}, text_only=True)
    assert validated.action == 'split'
    assert review_candidate(validated, _review('p1', 'p2', coverage='partial',
                                               uncovered_points=['图示'])).coverage == 'partial'


def test_review_with_missing_or_duplicate_key_or_leak_never_publishes():
    candidate = _validate(_candidate())
    for review in (_review('p1'), _review('p1', 'p1')):
        with pytest.raises(TheoryDesignError, match='覆盖'):
            review_candidate(candidate, review)
    review = _review(parts=[_check('p1', no_answer_leak='fail'), _check('p2')])
    with pytest.raises(TheoryDesignError, match='核对'):
        review_candidate(candidate, review)


def test_partial_coverage_requires_explanation_and_uncertain_clarification_is_not_safe():
    candidate = _candidate()
    candidate.update(scope_note='仅练习重试条件和次数', claimed_coverage='partial')
    review = _review('p1', 'p2', coverage='partial', uncovered_points=['总耗时'])
    review['parts'][0]['clarification_safe'] = 'unknown'
    reviewed = review_candidate(_validate(candidate), review)
    assert reviewed.coverage == 'partial'
    assert reviewed.public['scope_note'] == candidate['scope_note']
    assert reviewed.private['parts'][0]['clarification_safe'] is False
    assert reviewed.private['parts'][1]['clarification_safe'] is True
    with pytest.raises(TheoryDesignError, match='整题覆盖'):
        review_candidate(_validate(candidate), _review('p1', 'p2'))
    with pytest.raises(TheoryDesignError, match='未覆盖'):
        review_candidate(_validate(candidate), {**review, 'uncovered_points': []})


def test_insufficient_source_cannot_publish_a_guided_question():
    candidate = _candidate('insufficient')
    candidate.update(parts=[], claimed_coverage='unknown', issues=['缺少限制条件'])
    assert _validate(candidate).issues == ['缺少限制条件']
    with pytest.raises(TheoryDesignError, match='资料不足'):
        review_candidate(_validate(candidate), _review(coverage='unknown'))


def _progress(first='用户原文 😀\n  留空格  ', second='unable'):
    return {'answers': [
        {'part_key': 'p2', 'state': second, 'answer_text': ''},
        {'part_key': 'p1', 'state': 'answered', 'answer_text': first},
    ], 'note': '  原备注\n'}


def test_progress_is_ordered_and_preserves_the_exact_text():
    payload = _progress()
    saved, formatted = validate_progress(payload, ['p1', 'p2'], final=True)
    assert [part.part_key for part in saved.answers] == ['p1', 'p2']
    assert saved.note == payload['note']
    assert formatted == f'[小问 1·用户回答]\n{payload["answers"][1]["answer_text"]}\n\n[小问 2·明确不会]'
    assert validate_progress(copy.deepcopy(payload), ['p1', 'p2'], final=True) == (saved, formatted)


def test_draft_unanswered_and_explicit_unable_have_different_submission_semantics():
    payload = _progress(second='unanswered')
    draft, _ = validate_progress(payload, ['p1', 'p2'])
    assert draft.answers[-1].state == 'unanswered'
    with pytest.raises(TheoryDesignError, match='还未作答'):
        validate_progress(payload, ['p1', 'p2'], final=True)
    for part in payload['answers']:
        part.update(state='unable', answer_text='')
    finalized, body = validate_progress(payload, ['p1', 'p2'], final=True)
    assert all(part.state == 'unable' for part in finalized.answers)
    assert body is None


def test_progress_rejects_duplicate_keys_blank_answers_and_combined_length_overflow():
    with pytest.raises(TheoryDesignError, match='请填写'):
        validate_progress(_progress(first=' \n'), ['p1', 'p2'])
    payload = _progress()
    payload['answers'][0]['part_key'] = 'p1'
    with pytest.raises(TheoryDesignError, match='不一致'):
        validate_progress(payload, ['p1', 'p2'])
    _, shortest = validate_progress(_progress(first='x'), ['p1', 'p2'], final=True)
    remaining = MAX_ANSWER_LENGTH - len(shortest) + 1
    _, at_limit = validate_progress(_progress(first='字' * remaining), ['p1', 'p2'], final=True)
    assert len(at_limit) == MAX_ANSWER_LENGTH
    with pytest.raises(TheoryDesignError, match='合计'):
        validate_progress(_progress(first='字' * (remaining + 1)), ['p1', 'p2'])
