import copy

import pytest

from app.learning.theory_design_answers import MAX_ANSWER_LENGTH, validate_progress
from app.learning.theory_design_contract import (
    TheoryDesignError,
    assemble_wording,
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


@pytest.mark.parametrize('title', ['多模态', '温度参数', '幂等重试', 'GBDT比较重要的参数', '精确率和召回率'])
def test_keep_rejects_short_topic_without_an_answering_task(title):
    keep = {**_candidate('keep'), 'parts': []}
    with pytest.raises(TheoryDesignError, match='没有明确作答任务'):
        validate_candidate(keep, original_question=title, reference_ids=set())


@pytest.mark.parametrize('title', ['GQA 和 MQA 的区别', '幂等重试的条件', '缓存淘汰原理', '解释温度参数'])
def test_short_title_with_a_task_can_be_kept(title):
    keep = {**_candidate('keep'), 'parts': []}
    assert validate_candidate(keep, original_question=title, reference_ids=set()).action == 'keep'


@pytest.mark.parametrize(('condition', 'quote', 'background', 'message'), [
    ('fail', '只有同一个键和相同请求才能复用原回执', '', '关键作答条件'),
    ('pass', '来源没有这句', '', '冻结参考'),
    ('pass', '只有同一个键和相同请求才能复用原回执', '只有同一个键和相同请求才能复用原回执', '学习者可见'),
])
def test_evidence_review_rejects_lost_conditions_missing_evidence_and_visible_answers(
    condition, quote, background, message,
):
    candidate = _candidate('clarify')
    candidate['shared_context'] = background
    candidate = _validate(candidate)
    review = _review('p1')
    review['parts'][0].update(conditions_preserved=condition, source_quotes=[quote])
    context = {'question': '幂等重试', 'reference': '只有同一个键和相同请求才能复用原回执。', 'evidence_review': True}
    with pytest.raises(TheoryDesignError, match=message):
        review_candidate(candidate, review, context=context)


def test_structured_wording_applies_source_backed_conditions_to_the_whole_question():
    candidate = _candidate('clarify')
    candidate['shared_context'] = '两类情况的答案都已写在前言'
    candidate['parts'][0].update(
        question='相同请求与内容变化的请求应如何处理？',
        conditions=[{'text': '同一用户使用同一个幂等键', 'source_quote': '同一用户使用同一个幂等键'}],
        answer_quotes=['相同内容复用原回执', '不同内容返回冲突'],
        explanation='先做一次查询即可保证并发幂等',
    )
    context = {'structured_wording': True,
               'reference': '同一用户使用同一个幂等键时，相同内容复用原回执；不同内容返回冲突。'}
    projected = assemble_wording(_validate(candidate), context)
    part = projected.parts[0]
    assert part.question.startswith('作答条件：同一用户使用同一个幂等键。\n')
    assert part.explanation.endswith('1. 相同内容复用原回执\n2. 不同内容返回冲突')
    assert '查询' not in part.explanation and projected.shared_context == ''
    candidate['parts'][0]['answer_quotes'] = ['先查就一定不会重复写入']
    with pytest.raises(TheoryDesignError, match='冻结参考'):
        assemble_wording(_validate(candidate), context)


@pytest.mark.parametrize(('question', 'condition', 'message'), [
    ('检索有时查不到资料，为什么会这样？', None, '没有解释原因'),
    ('发生漏召时没有查到关键证据。这个问题是什么？', None, '独立背景句'),
    ('K/V 头如何共享？按 KV 缓存体积排序。', None, '多个作答任务'),
    ('RAG 会遇到哪些问题，以及两项评估有何区别？', None, '多个作答任务'),
    ('请求内容不同时结果是什么？', '请求内容相同', '作答条件与其他分支冲突'),
    ('图文模型有两大类技术路线，请分别解释其适用任务。', None, '完整分类'),
])
def test_structured_wording_rejects_unsupported_or_conflicting_questions(question, condition, message):
    candidate = _candidate('clarify')
    reference = '检索有时查不到相关资料。请求内容相同。'
    candidate['parts'][0].update(
        question=question,
        answer_quotes=['检索有时查不到相关资料'],
        conditions=[{'text': condition, 'source_quote': condition}] if condition else [],
    )
    with pytest.raises(TheoryDesignError, match=message):
        assemble_wording(_validate(candidate), {'structured_wording': True, 'reference': reference})


@pytest.mark.parametrize(('wording', 'missing'), [
    ('服务器持有幂等键时，对相同请求内容与不同请求内容分别如何响应？', '同一个幂等键'),
    ('两次使用同一个幂等键时，相同请求内容和不同请求内容会怎样？', '同一用户'),
    ('同一用户使用同一个幂等键时，相同请求内容和不同请求内容会怎样？', ''),
])
def test_idempotent_retry_compares_payloads_under_frozen_identity_scope(wording, missing):
    reference = '使用幂等键时同一用户的相同请求内容复用原结果；同一键提交不同内容时返回冲突。'
    candidate = _candidate('clarify')
    candidate['parts'][0].update(question=wording, answer_quotes=[reference], conditions=[])
    context = {'structured_wording': True, 'reference': reference, 'question': '幂等重试'}
    if missing:
        with pytest.raises(TheoryDesignError, match=missing):
            assemble_wording(_validate(candidate), context)
    else:
        assert assemble_wording(_validate(candidate), context).parts[0].question == wording


def test_asking_for_an_unnamed_method_cannot_give_its_mechanism_in_the_question():
    candidate = _candidate('clarify')
    reference = '另一类做法把图像特征投影为视觉 token，交给自回归语言模型。'
    candidate['parts'][0].update(
        question='哪种多模态方法将图像特征投影为视觉 token 后交给自回归语言模型？',
        answer_quotes=[reference], conditions=[],
    )
    with pytest.raises(TheoryDesignError, match='题干已描述'):
        assemble_wording(_validate(candidate), {'structured_wording': True, 'reference': reference})


def test_retrieval_or_queue_detail_cannot_restate_a_given_method():
    candidate = _candidate('clarify')
    reference = '其次以业务键去重，以防至少一次投递产生重复消费。'
    candidate['parts'][0].update(
        question='在至少一次投递中，如何利用业务键去重机制防止消息重复消费？',
        answer_quotes=[reference], conditions=[],
    )
    with pytest.raises(TheoryDesignError, match='没有说明其实现细节'):
        assemble_wording(_validate(candidate), {'structured_wording': True, 'reference': reference})


def test_scoped_split_keeps_questions_with_substantive_answer_evidence():
    candidate = _candidate()
    candidate['parts'][0].update(
        question='评估检索命中与回答可验证性有何区别？',
        conditions=[], answer_quotes=['评估检索命中与回答可验证性是不同任务。'],
    )
    candidate['parts'][1].update(
        question='检索阶段会遇到什么问题？',
        conditions=[], answer_quotes=['检索可能漏掉证据。'],
    )
    result = assemble_wording(_validate(candidate), {
        'structured_wording': True, 'design_context_version': 2, 'question': 'RAG 的问题',
        'reference': '检索可能漏掉证据。评估检索命中与回答可验证性是不同任务。',
    })
    assert result.action == 'clarify' and result.claimed_coverage == 'partial'
    assert [(part.key, part.question) for part in result.parts] == [('p1', '检索阶段会遇到什么问题？')]


def test_structured_wording_restores_a_near_verbatim_excerpt_from_the_source():
    candidate = _candidate('clarify')
    candidate['parts'][0].update(conditions=[], answer_quotes=['系统尽量保持等值条目的原始相对排序关系'])
    source = '排序结果尽量保持等值条目的原始相对排序关系。'
    context = {'structured_wording': True, 'reference': source}
    result = assemble_wording(_validate(candidate), context)
    assert result.parts[0].answer_quotes == [source]
    assert '系统尽量' not in result.parts[0].explanation


def test_verified_short_topic_can_only_count_as_partial_practice():
    candidate = _validate(_candidate('clarify'))
    review = _review('p1')
    review['parts'][0].update(conditions_preserved='pass', source_quotes=['共有两种架构'])
    context = {'question': '多模态', 'reference': '共有两种架构。', 'evidence_review': True}
    assert review_candidate(candidate, review, context=context).coverage == 'partial'
    assert review_candidate(candidate, review).coverage == 'full'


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
