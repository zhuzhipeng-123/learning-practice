import json
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event, get_ident

import pytest

from app.adapters.agnes import (
    AgnesAuthenticationError,
    AgnesConnectionError,
    AgnesRateLimitError,
    AgnesReply,
    AgnesResponseError,
)
from app.core import model_execution
from app.core.llm_config import save_module_config
from app.core.plugin_runtime import (
    PluginUnavailable,
    application_registry,
    bind_runtime,
    release_runtime,
    runtime_for,
)
from app.learning.interview import start_session
from app.learning.practice import start_attempt
from app.learning.sync import publish_snapshot
from app.learning.theory_design_evidence import guided_evidence
from app.learning.theory_design_progress import save_design_progress
from app.learning.theory_design_state import read_design_state, request_design_retry
from app.learning.theory_design_submission import submit_design_progress
from app.plugins.assessment import theory_design_jobs as worker
from app.plugins.assessment.theory_design_execution import design_row
from app.plugins.assessment.theory_design_intent import prepare_design
from app.plugins.assessment.theory_design_prompts import GENERATION_PURPOSE, REVIEW_PURPOSE
from app.plugins.today.tasks import create_daily_plan
from app.storage.database import connect_database
from app.storage.transactions import transaction
from tests.helpers import disable
from tests.learning_fixtures import NOW, pool
from tests.source_fixtures import blocks


def _tasks(connection, count=1):
    pool(connection, count, 'theory')
    plan = create_daily_plan(connection, NOW.date(), 0, count, {}, 'p3-plan')
    connection.commit()
    return [row['id'] for row in plan['tasks']]


@pytest.fixture
def task(database, monkeypatch):
    monkeypatch.setenv('AGNES_API_KEY', 'synthetic-only')
    return _tasks(database)[0]


def _candidate(*, title='分开回忆的题目', action='split'):
    parts = [{'key': f'p{index}', 'question': title if title.endswith('？') else title + str(index), 'source_points': ['原考点'],
              'evidence_refs': [], 'clarification': '仅澄清问法', 'hint': '独立提示',
              'explanation': '仅供展开的 AI 讲解'} for index in range(1, 3 if action == 'split' else 2)]
    return {'format_version': 1, 'action': action, 'shared_context': '必要背景', 'scope_note': '',
            'claimed_coverage': 'full', 'parts': parts, 'issues': []}


def _review(source, *, reject=False):
    keys = source['learner_view']['questions']
    checks = dict.fromkeys(('clarity', 'question_answer_match', 'source_support', 'factual_consistency',
                            'no_answer_leak', 'clarification_safe'), 'pass')
    return {'format_version': 1, 'coverage': 'full', 'uncovered_points': [],
            'group_issues': ['背景提前交代答案'] if reject else [],
            'parts': [{'part_key': key, **checks, 'issues': []} for key in keys]}


def _client(monkeypatch, responder):
    calls = []

    class Model:
        def __init__(self, config):
            self.config = config

        def complete(self, messages, max_tokens):
            source = json.loads(messages[1]['content'])
            calls.append((self.config, messages))
            value = responder(self.config['module'], source, messages)
            if self.config['module'] == GENERATION_PURPOSE and isinstance(value, dict):
                for part in value.get('parts', []):
                    part.setdefault('conditions', [])
                    part.setdefault('answer_quotes', [source['reference'].strip()[:20]])
            if self.config['module'] == REVIEW_PURPOSE and isinstance(value, dict):
                excerpts = source['answer_view']
                for part in value.get('parts', []):
                    part.setdefault('conditions_preserved', 'pass')
                    part.setdefault('source_quotes', [source['reference'].strip()[:20]])
                    part.setdefault('answer_refs', list(range(1, len(excerpts.get(part.get('part_key', part.get('key')), ())) + 1)))
            return AgnesReply(value if isinstance(value, str) else json.dumps(value, ensure_ascii=False),
                              'synthetic', None)

    monkeypatch.setattr(model_execution, 'client_for_config', Model)
    return calls


def _prepared(database, task):
    design = prepare_design(database, task)
    assert design_row(database, design)['status'] == 'queued'
    return design


def _request(connection, design):
    return dict(connection.execute(
        'SELECT r.* FROM model_request r JOIN theory_task_design d ON d.generation_job_id=r.job_id WHERE d.id=?',
        (design,),
    ).fetchone())


def test_expired_queue_is_read_only_until_retry_and_never_calls_agnes(database, task, monkeypatch):
    design = _prepared(database, task)
    until = (datetime.now(UTC) - timedelta(minutes=3, seconds=1)).isoformat()
    database.execute('UPDATE theory_task_design SET updated_at=? WHERE id=?', (until, design))
    database.commit()
    calls = _client(monkeypatch, lambda *args: pytest.fail('expired queue must not call Agnes'))
    state = read_design_state(database, task)
    assert state['status'] == 'failed' and state['error_code'] == 'design_timeout' and state['can_retry']
    assert state['wait_ms'] == 0 and design_row(database, design)['status'] == 'queued'
    assert worker.run_design(database, design) == 'failed' and not calls
    assert design_row(database, design)['error_code'] == 'design_timeout'
    request = _request(database, design)['input_json']
    assert request_design_retry(database, task, design, 'timeout-retry')
    state = read_design_state(database, task)
    assert state['status'] == 'queued' and 0 < state['wait_ms'] <= 180000
    assert _request(database, design)['input_json'] == request


def test_review_and_generation_share_deadline_and_late_review_cannot_publish(database, task, monkeypatch):
    design = _prepared(database, task)
    started = datetime.fromisoformat(design_row(database, design)['updated_at'])
    expected = (started + timedelta(minutes=3)).isoformat()
    path = database.execute('PRAGMA database_list').fetchone()[2]

    def responder(purpose, source, messages):
        if purpose == GENERATION_PURPOSE:
            return _candidate()
        with closing(connect_database(path)) as other, transaction(other):
            deadlines = other.execute(
                'SELECT x.deadline_at FROM model_job_execution x JOIN model_job j ON j.id=x.job_id '
                'WHERE j.purpose IN (?,?)', (GENERATION_PURPOSE, REVIEW_PURPOSE),
            ).fetchall()
            assert [row[0] for row in deadlines] == [expected, expected]
            other.execute('UPDATE theory_task_design SET updated_at=? WHERE id=?',
                          ((started - timedelta(minutes=3)).isoformat(), design))
        return _review(source)

    calls = _client(monkeypatch, responder)
    assert worker.run_design(database, design) == 'failed'
    state = read_design_state(database, task)
    assert state['public'] is None and state['error_code'] == 'design_timeout'
    assert [config['module'] for config, _ in calls] == [GENERATION_PURPOSE, REVIEW_PURPOSE]
    assert start_attempt(database, task, 'daily', NOW)


@pytest.mark.parametrize('action,count', [('clarify', 1), ('split', 2), ('split', 8)])
def test_registered_workflow_uses_frozen_input_and_publishes_only_verified_wording(database, task, monkeypatch, action, count):
    design = _prepared(database, task)
    original = _request(database, design)
    assert prepare_design(database, task) == design
    assert database.execute('SELECT COUNT(*) FROM model_job').fetchone()[0] == 1
    context = json.loads(original['input_json'])
    candidate = _candidate(action=action)
    candidate['parts'] = [
        {**candidate['parts'][0], 'key': f'p{i}', 'question': f'问题 {i}'} for i in range(1, count + 1)
    ]
    calls = _client(monkeypatch, lambda purpose, source, messages: (
        candidate if purpose == GENERATION_PURPOSE else _review(source)))
    assert worker.run_design(database, design) == 'ready'
    assert [config['module'] for config, _ in calls] == [GENERATION_PURPOSE, REVIEW_PURPOSE]
    generation, checking = [messages for _, messages in calls]
    assert '原题已写出答案时' in generation[0]['content']
    assert '先独立阅读' in checking[0]['content'] and '原题已写出答案时' not in checking[0]['content']
    generation_data, checking_data = [json.loads(messages[1]['content']) for messages in (generation, checking)]
    for data in (generation_data, checking_data):
        assert {'source_id', 'question_version_id', 'reference_ids', 'candidate'}.isdisjoint(data)
    assert set(checking_data['learner_view']['questions']) == set(checking_data['answer_view'])
    assert 'learner_view' not in generation_data and 'reference_excerpt_options' not in checking_data
    assert all('evidence_refs' not in messages[0]['content'] for messages in (generation, checking))
    assert calls[0][0]['design_guide_sha256'] == calls[1][0]['design_guide_sha256']
    row = design_row(database, design)
    assert '讲解依据' not in row['public_json'] and '讲解依据' in row['private_json']
    assert '仅供展开的 AI 讲解' not in row['private_json']
    assert len(json.loads(row['public_json'])['parts']) == len(candidate['parts'])
    assert database.execute('SELECT COUNT(*) FROM task').fetchone()[0] == 1
    assert database.execute('SELECT COUNT(*) FROM attempt').fetchone()[0] == 0
    assert database.execute('SELECT prompt FROM question_version WHERE id=?',
                            (row['question_version_id'],)).fetchone()[0] == context['question']
    with transaction(database):
        database.execute("UPDATE theory_task_design SET status='interrupted' WHERE id=?", (design,))
    assert worker.run_design(database, design) == 'ready'
    assert design_row(database, design)['output_hash'] == row['output_hash']
    assert len(calls) == 2
    identity = start_attempt(database, task, 'daily', NOW, presentation='guided',
                             design_id=design, output_hash=row['output_hash'])
    progress = {'answers': [{'part_key': part['key'], 'state': 'answered',
                             'answer_text': f"作答 {part['key']}"} for part in candidate['parts']], 'note': '备注'}
    saved = save_design_progress(database, task, design, 1, progress, 'all-parts-draft')
    completed = submit_design_progress(database, task, design, saved['revision'], progress, 'all-parts-submit')
    assert completed['attempt_id'] == identity
    assert [part['answer_text'] for part in guided_evidence(database, [identity])[identity]['parts']] == [
        part['answer_text'] for part in progress['answers']
    ]
    assert database.execute('SELECT COUNT(*) FROM attempt').fetchone()[0] == 1


def test_review_revision_once_then_keep_rejected_attempts_and_retry_original_settings(database, task, monkeypatch):
    design = _prepared(database, task)
    original = _request(database, design)
    first_pass = True

    def responder(purpose, context, messages):
        if purpose == REVIEW_PURPOSE:
            return _review(context, reject=first_pass)
        return _candidate(title='核对后题目' if len(messages) == 4 else '初稿')

    calls = _client(monkeypatch, responder)
    assert worker.run_design(database, design) == 'failed'
    assert [config['module'] for config, _ in calls] == [GENERATION_PURPOSE, REVIEW_PURPOSE] * 2
    assert design_row(database, design)['public_json'] is None
    audit = json.loads(design_row(database, design)['quality_json'])
    assert len(audit) == 4 and sum(bool(row['review_job_id']) for row in audit) == 2
    assert all('response_text' in row for row in audit if not row['review_job_id'])
    save_module_config(database, GENERATION_PURPOSE, 'new-generator', 'new gen prompt', 2048)
    save_module_config(database, REVIEW_PURPOSE, 'new-reviewer', 'new check prompt', 2048)
    monkeypatch.setattr('app.core.llm_config.load_design_guide', lambda: pytest.fail('retry must keep frozen guide'))
    first_pass = False
    assert worker.run_design(database, design) == 'ready'
    assert calls[4][0] == calls[0][0] and calls[5][0] == calls[1][0]
    saved = _request(database, design)
    assert {key: saved[key] for key in ('job_id', 'input_json', 'config_json', 'prompt_hash')} == {
        key: original[key] for key in ('job_id', 'input_json', 'config_json', 'prompt_hash')
    }
    assert len(json.loads(design_row(database, design)['quality_json'])) == 6


def test_successful_bounded_revision_publishes_the_second_checked_candidate(database, task, monkeypatch):
    design = _prepared(database, task)

    def responder(purpose, context, messages):
        if purpose == REVIEW_PURPOSE:
            return _review(context, reject=context['learner_view']['questions']['p1'].startswith('初稿'))
        return _candidate(title='修订题' if len(messages) == 4 else '初稿')

    calls = _client(monkeypatch, responder)
    assert worker.run_design(database, design) == 'ready'
    assert len(calls) == 4 and '修订题' in design_row(database, design)['public_json']


@pytest.mark.parametrize('initial', ['keep_label', 'wrong_count', 'repeated_count', 'unknown_reference', 'missing_evidence'])
def test_topic_only_wording_and_action_count_share_one_revision(database, task, monkeypatch, initial):
    from app.learning.theory_design_state import card_designs

    database.execute("UPDATE question_version SET prompt='### DAPO' WHERE id=(SELECT question_version_id FROM task WHERE id=?)",
                     (task,))
    database.commit()
    design = _prepared(database, task)
    frozen = _request(database, design)
    card = {'id': task, 'question_type': 'theory', 'status': 'pending', 'prompt': '### DAPO'}
    queued_card = card_designs(database, [card])[task]
    assert queued_card == {'question': '请用自己的话说明什么是 DAPO。', 'status': '正在整理问法', 'pending': True}

    def responder(purpose, context, messages):
        if purpose == REVIEW_PURPOSE:
            assert '候选通过时填 []' in messages[0]['content']
            return _review(context)
        if len(messages) == 4 and initial != 'repeated_count':
            assert 'clarify 恰好一问' in messages[-1]['content']
            assert 'answer_ids 或 answer_quotes' in messages[-1]['content']
            return _candidate(title='DAPO 的主要目标是什么？', action='clarify')
        if initial == 'keep_label':
            return {**_candidate(), 'action': 'keep', 'parts': [], 'shared_context': ''}
        if initial == 'unknown_reference':
            candidate = _candidate(action='clarify')
            candidate['parts'][0]['evidence_refs'] = ['unknown-block']
            return candidate
        if initial == 'missing_evidence':
            candidate = _candidate(action='clarify')
            candidate['parts'][0]['answer_quotes'] = []
            return candidate
        return {**_candidate(), 'action': 'clarify'}

    calls = _client(monkeypatch, responder)
    status = worker.run_design(database, design)
    saved = design_row(database, design)
    assert [len(messages) for config, messages in calls if config['module'] == GENERATION_PURPOSE] == [2, 4]
    assert frozen['config_json'] == _request(database, design)['config_json']
    assert frozen['input_json'] == _request(database, design)['input_json']
    assert database.execute("SELECT prompt FROM question_version WHERE id=(SELECT question_version_id FROM task WHERE id=?)",
                            (task,)).fetchone()[0] == '### DAPO'
    if initial == 'repeated_count':
        assert status == 'failed' and saved['public_json'] is None and len(calls) == 2
    else:
        assert status == 'ready' and len(calls) == 3
        visible = card_designs(database, [card])[task]
        assert 'DAPO 的主要目标是什么？' in visible['question']
        assert visible['status'] == '已整理' and not visible['pending']
        assert 'AI 讲解' not in json.dumps(visible, ensure_ascii=False)


@pytest.mark.parametrize('problem', ['truncated', 'missing', 'duplicate', 'unknown_reference', 'review_key'])
def test_bad_model_output_never_publishes(database, task, monkeypatch, problem):
    design = _prepared(database, task)
    candidate = _candidate()
    if problem == 'missing':
        candidate['parts'][0]['answer_quotes'] = []
    elif problem == 'duplicate':
        candidate['parts'][1]['key'] = 'p1'
    elif problem == 'unknown_reference':
        candidate['parts'][0]['evidence_refs'] = ['false-source']
    calls = _client(monkeypatch, lambda purpose, source, messages: (
        '{' if problem == 'truncated' else candidate
    ) if purpose == GENERATION_PURPOSE else {**_review(source), 'parts': []})
    assert worker.run_design(database, design) == 'failed'
    assert len(calls) == {'review_key': 3, 'unknown_reference': 2, 'missing': 2, 'truncated': 2}.get(problem, 1)
    row = design_row(database, design)
    assert row['public_json'] is None and row['output_hash'] is None and row['error_code'] == 'model_failed'
    assert json.loads(row['quality_json'])
    assert database.execute('SELECT status FROM task WHERE id=?', (task,)).fetchone()[0] == 'pending'


@pytest.mark.parametrize('evidence_fields', [
    {'answer_quotes': '处理前保存固定示例的结果'},
    {'answer_ids': [2], 'explanation': '', 'source_points': []},
    {'answer_ids': ['2']},
    {'evidence_refs': ['2'], 'answer_quotes': []},
    {'evidence_refs': ['2'], 'answer_ids': [2]},
    {'answer_ids': [3]},
    {'answer_ids': [True]},
])
def test_compact_structured_draft_resolves_only_frozen_evidence(database, task, monkeypatch, evidence_fields):
    database.execute('UPDATE question_version SET reference_text=? '
                     'WHERE id=(SELECT question_version_id FROM task WHERE id=?)',
                     ('适用对象限于测试条目。处理前保存固定示例的结果。', task))
    database.commit()
    design = _prepared(database, task)

    def responder(purpose, source, messages):
        if purpose == GENERATION_PURPOSE:
            assert source['reference_excerpt_options']['2'] == '处理前保存固定示例的结果。'
            return {'format_version': 1, 'action': 'clarify',
                    'parts': [{'key': 'p1', 'question': '要点是什么？',
                               'conditions': ['适用对象限于测试条目'], **evidence_fields}]}
        assert source['learner_view']['questions']['p1'].startswith('作答条件：适用对象限于测试条目')
        assert '处理前保存固定示例的结果' in source['answer_view']['p1']['1']
        review = _review(source)
        review.update(coverage='partial', uncovered_points=['只练文字包含的考点'])
        return review

    calls = _client(monkeypatch, responder)
    invalid = evidence_fields.get('answer_ids') in ([3], [True])
    assert worker.run_design(database, design) == ('failed' if invalid else 'ready')
    if invalid:
        assert all(config['module'] == GENERATION_PURPOSE for config, _ in calls)


def test_fit_repair_can_narrow_after_a_malformed_revision(database, task, monkeypatch):
    database.execute('UPDATE question_version SET prompt=?,reference_text=? '
                     'WHERE id=(SELECT question_version_id FROM task WHERE id=?)',
                     ('检索可靠性', '检索可能返回语义相近的无效片段，也可能漏掉证据。', task))
    database.commit()
    design = _prepared(database, task)

    def responder(purpose, context, messages):
        if purpose == REVIEW_PURPOSE:
            assert context['learner_view']['questions']['p1'] == '检索可能出现什么问题？'
            return _review(context)
        part = {'key': 'p1', 'question': '检索为什么会返回无效片段？', 'answer_ids': [1]}
        candidate = {'format_version': 1, 'action': 'clarify', 'parts': [part]}
        if len(messages) == 2:
            return candidate
        if '重做一道窄题' not in messages[-1]['content']:
            return {**candidate, 'parts': [part, {**part, 'key': 'p2'}]}
        return {**candidate, 'parts': [{**part, 'question': '检索可能出现什么问题？'}]}

    calls = _client(monkeypatch, responder)
    assert worker.run_design(database, design) == 'ready'
    assert [config['module'] for config, _ in calls] == [GENERATION_PURPOSE] * 3 + [REVIEW_PURPOSE]


def test_cited_excerpt_indices_must_cover_the_published_explanation(database, task, monkeypatch):
    design = _prepared(database, task)

    def responder(purpose, source, messages):
        if purpose == GENERATION_PURPOSE:
            return _candidate(action='clarify')
        review = _review(source)
        review['parts'][0]['answer_refs'] = []
        return review

    calls = _client(monkeypatch, responder)
    assert worker.run_design(database, design) == 'failed'
    assert [config['module'] for config, _ in calls] == [GENERATION_PURPOSE, REVIEW_PURPOSE, REVIEW_PURPOSE] * 2
    assert design_row(database, design)['public_json'] is None


@pytest.mark.parametrize('fault', ['private', 'wrong_local_index', 'partial_scope'])
def test_contradictory_review_rechecks_the_exact_same_question(database, task, monkeypatch, fault):
    design = _prepared(database, task)

    def responder(purpose, source, messages):
        if purpose == GENERATION_PURPOSE:
            return _candidate(action='clarify')
        assert set(source['answer_view']['p1']) == {'1'}
        review = _review(source)
        if len(messages) == 2:
            if fault == 'private':
                review['group_issues'] = ['讲解直接给出了问题的完整答案']
            elif fault == 'partial_scope':
                review.update(coverage='partial', uncovered_points=['参考中的额外边界'],
                              group_issues=['未考查补充边界'])
            else:
                review['parts'][0]['answer_refs'] = [1, 2]
        else:
            assert '不能把 answer_view 当题干' in messages[-1]['content']
        return review

    calls = _client(monkeypatch, responder)
    assert worker.run_design(database, design) == 'ready'
    assert [config['module'] for config, _ in calls] == [GENERATION_PURPOSE, REVIEW_PURPOSE, REVIEW_PURPOSE]
    assert calls[1][1][1] == calls[2][1][1]


def test_malformed_review_rechecks_same_candidate_once(database, task, monkeypatch):
    design = _prepared(database, task)

    def responder(purpose, source, messages):
        if purpose == GENERATION_PURPOSE:
            return _candidate(action='clarify')
        review = _review(source)
        if len(messages) == 2:
            review['parts'].append({**review['parts'][0], 'part_key': 'p2'})
        else:
            assert 'parts 只能包含 p1' in messages[-1]['content']
        return review

    calls = _client(monkeypatch, responder)
    assert worker.run_design(database, design) == 'ready'
    assert [config['module'] for config, _ in calls] == [GENERATION_PURPOSE, REVIEW_PURPOSE, REVIEW_PURPOSE]
    assert calls[1][1][1] == calls[2][1][1]


@pytest.mark.parametrize('reference_supports_question', [True, False])
def test_initial_insufficient_is_reconsidered_once(database, task, monkeypatch, reference_supports_question):
    design = _prepared(database, task)

    def responder(purpose, context, messages):
        if purpose == REVIEW_PURPOSE:
            return _review(context)
        if len(messages) == 4:
            assert 'reference_ids 只是标识符' in messages[-1]['content']
            if reference_supports_question:
                return _candidate(action='clarify')
        return {**_candidate(), 'action': 'insufficient', 'parts': [],
                'claimed_coverage': 'unknown', 'issues': ['初步判断资料不够'], 'evidence_refs': ['未使用']}

    calls = _client(monkeypatch, responder)
    assert worker.run_design(database, design) == ('ready' if reference_supports_question else 'insufficient')
    expected = [GENERATION_PURPOSE, GENERATION_PURPOSE]
    if reference_supports_question:
        expected.append(REVIEW_PURPOSE)
    assert [config['module'] for config, _ in calls] == expected


def test_keep_with_answer_in_parentheses_reviews_the_safe_stem(database, task, monkeypatch):
    original = '为什么先确认幂等键再落库（否则重试会重复写入）'
    database.execute('UPDATE question_version SET prompt=?,reference_text=? '
                     'WHERE id=(SELECT question_version_id FROM task WHERE id=?)',
                     (original, '先占有幂等键可降低重复写入风险。', task))
    database.commit()
    design = _prepared(database, task)

    def responder(purpose, context, messages):
        if purpose == REVIEW_PURPOSE:
            assert context['learner_view']['questions'] == {'p1': '为什么先确认幂等键再落库？'}
            assert 'reference_excerpt_options' not in context
            return _review(context)
        return {'format_version': 1, 'action': 'keep'}

    calls = _client(monkeypatch, responder)
    assert worker.run_design(database, design) == 'ready'
    assert [config['module'] for config, _ in calls] == [GENERATION_PURPOSE, REVIEW_PURPOSE]
    assert '否则重试会重复写入' not in design_row(database, design)['public_json']


@pytest.mark.parametrize('approval', ['pass', 'fail', None])
def test_published_hint_requires_explicit_independent_approval(database, task, monkeypatch, approval):
    design = _prepared(database, task)

    def responder(purpose, context, messages):
        if purpose == GENERATION_PURPOSE:
            return _candidate(action='clarify')
        assert context['optional_hint'] == {'p1': '独立提示'}
        review = _review(context)
        if approval is not None:
            review['parts'][0]['hint_safe'] = approval
        return review

    _client(monkeypatch, responder)
    assert worker.run_design(database, design) == 'ready'
    saved_hint = json.loads(design_row(database, design)['private_json'])['parts'][0]['hint']
    assert saved_hint == ('独立提示' if approval == 'pass' else '')


def test_inline_definition_with_answer_keeps_only_the_clean_question(database, task, monkeypatch):
    original = '什么是稳定排序，也就是相等元素保持原顺序？'
    reference = '稳定排序会保持相等元素的原有相对顺序。'
    database.execute('UPDATE question_version SET prompt=?,reference_text=? '
                     'WHERE id=(SELECT question_version_id FROM task WHERE id=?)', (original, reference, task))
    database.commit()
    design = _prepared(database, task)

    def responder(purpose, context, messages):
        if purpose == REVIEW_PURPOSE:
            assert context['learner_view']['questions'] == {'p1': '什么是稳定排序？'}
            return _review(context)
        candidate = _candidate(action='clarify', title='稳定排序如何处理相等元素？')
        candidate['parts'][0]['answer_quotes'] = [reference]
        return candidate

    _client(monkeypatch, responder)
    assert worker.run_design(database, design) == 'ready'
    assert '也就是' not in design_row(database, design)['public_json']


def test_coverage_revision_does_not_turn_uncovered_points_into_extra_questions(database, task, monkeypatch):
    design = _prepared(database, task)

    def responder(purpose, context, messages):
        if purpose == REVIEW_PURPOSE:
            review = _review(context)
            review.update(coverage='partial', uncovered_points=['参考不支持的额外考点'])
            return review
        candidate = _candidate(action='clarify')
        if len(messages) == 4:
            assert '只支持局部覆盖' in messages[-1]['content']
            assert '参考不支持的额外考点' not in messages[-1]['content']
            candidate.update(claimed_coverage='partial', scope_note='只练参考文字支持的内容')
        return candidate

    calls = _client(monkeypatch, responder)
    assert worker.run_design(database, design) == 'ready'
    assert len(calls) == 4 and design_row(database, design)['coverage_status'] == 'partial'


@pytest.mark.parametrize('clarification_safe', [True, False])
def test_review_accepts_known_field_variants_without_exposing_unsafe_help(
    database, task, monkeypatch, clarification_safe,
):
    design = _prepared(database, task)

    def responder(purpose, context, messages):
        if purpose == GENERATION_PURPOSE:
            return _candidate(action='clarify')
        review = _review(context)
        part = review['parts'][0]
        part['key'] = part.pop('part_key')
        part['clarification_safe'] = clarification_safe
        return review

    _client(monkeypatch, responder)
    assert worker.run_design(database, design) == 'ready'
    saved = design_row(database, design)
    part = json.loads(saved['private_json'])['parts'][0]
    assert part['clarification_safe'] is clarification_safe
    assert 'clarification' not in json.loads(saved['public_json'])['parts'][0]


@pytest.mark.parametrize('review_coverage', ['partial', 'full'])
def test_mixed_reference_uses_text_only_and_never_publishes_full_coverage(
    database, task, monkeypatch, review_coverage,
):
    version = database.execute('SELECT question_version_id FROM task WHERE id=?', (task,)).fetchone()[0]
    database.execute("UPDATE question_version SET prompt='各种注意力头',reference_text='GQA、MQA 以不同方式共享 KV' "
                     'WHERE id=?', (version,))
    resources = [
        {'kind': 'media', 'role': 'reference', 'block_id': 'diagram', 'status': 'complete',
         'path': 'diagram.png', 'sha256': 'a' * 64},
        {'kind': 'ordered_content', 'role': 'reference', 'status': 'complete', 'nodes': [
            {'kind': 'text', 'block_id': 'text', 'text': 'GQA、MQA 以不同方式共享 KV'},
            {'kind': 'media', 'block_id': 'diagram'},
        ]},
    ]
    database.execute('UPDATE version_resources SET reference_ids_json=?,materials_json=? WHERE version_id=?',
                     (json.dumps(['text', 'diagram']), json.dumps(resources), version))
    database.commit()
    design = _prepared(database, task)
    ctx = json.loads(_request(database, design)['input_json'])
    assert ctx['reference_ids'] == ['text']
    assert ctx['reference_scope'] == 'text_only'
    assert 'diagram' not in json.dumps(ctx)

    def responder(purpose, source, messages):
        assert source['reference_scope'] == 'text_only'
        if purpose == REVIEW_PURPOSE:
            review = _review(source)
            if review_coverage == 'partial':
                review.update(coverage='partial', uncovered_points=['图示未纳入'])
            return review
        candidate = _candidate(action='clarify', title='GQA 和 MQA 的 KV 共享方式有什么不同？')
        candidate.update(shared_context='', claimed_coverage=review_coverage, scope_note='')
        return candidate

    calls = _client(monkeypatch, responder)
    status = worker.run_design(database, design)
    saved = design_row(database, design)
    assert status == 'ready' and saved['coverage_status'] == 'partial'
    assert '图示' not in json.loads(saved['public_json'])['parts'][0]['question']
    assert json.loads(saved['public_json'])['scope_note'] == '仅覆盖冻结参考中的文字，不使用图示细节。'
    state = read_design_state(database, task)
    assert state['public']['scope_note'] == '本次练习只覆盖原题的一部分。'
    assert state['output_hash'] == saved['output_hash']
    assert len(calls) == 2


@pytest.mark.parametrize('archived_text', [True, False])
def test_sheet_reference_uses_only_the_frozen_text(database, task, monkeypatch, archived_text):
    version = database.execute('SELECT question_version_id FROM task WHERE id=?', (task,)).fetchone()[0]
    sheet = '参数,作用\nmax_depth,限制树深度'
    reference = sheet if archived_text else '冻结参考未包含表格文字'
    database.execute("UPDATE question_version SET prompt='GBDT 参数', reference_text=? WHERE id=?",
                     (reference, version))
    materials = [
        {'kind': 'sheet', 'role': 'reference', 'status': 'complete', 'block_id': 'parameters', 'text': sheet},
        {'kind': 'ordered_content', 'role': 'reference', 'status': 'complete',
         'nodes': [{'kind': 'sheet', 'block_id': 'parameters'}]},
    ]
    database.execute('UPDATE version_resources SET reference_ids_json=?,materials_json=? WHERE version_id=?',
                     (json.dumps(['parameters']), json.dumps(materials), version))
    database.commit()

    def responder(purpose, source, messages):
        assert archived_text and source['reference'] == sheet
        assert 'reference_ids' not in source and 'reference_scope' not in source
        if purpose == REVIEW_PURPOSE:
            return _review(source)
        candidate = _candidate(action='clarify', title='GBDT 的 max_depth 参数有什么作用？')
        candidate['parts'][0]['evidence_refs'] = ['parameters']
        return candidate

    calls = _client(monkeypatch, responder)
    design = prepare_design(database, task)
    if archived_text:
        assert worker.run_design(database, design) == 'ready'
        assert [config['module'] for config, _ in calls] == [GENERATION_PURPOSE, REVIEW_PURPOSE]
    else:
        row = design_row(database, design)
        assert row['status'] == 'skipped' and row['generation_job_id'] is None
        assert row['error_code'] == 'source_unavailable' and not calls


@pytest.mark.parametrize('problem', ['media', 'prompt_image', 'guide_missing', 'oversize'])
def test_unusable_input_is_skipped_before_model_work(database, task, monkeypatch, problem):
    version = database.execute('SELECT question_version_id FROM task WHERE id=?', (task,)).fetchone()[0]
    if problem == 'media':
        database.execute('UPDATE version_resources SET materials_json=? WHERE version_id=?',
                         (json.dumps([{'kind': 'media', 'status': 'complete', 'role': 'reference'}]), version))
    elif problem == 'prompt_image':
        database.execute('UPDATE version_resources SET materials_json=? WHERE version_id=?',
                         (json.dumps([{'kind': 'media', 'status': 'complete', 'role': 'prompt',
                                       'block_id': 'diagram', 'path': 'diagram.png', 'sha256': 'a' * 64}]), version))
    elif problem == 'guide_missing':
        monkeypatch.setattr('app.learning.theory_design_guide.PROJECT_ROOT', Path(__file__).parent)
    else:
        database.execute('UPDATE question_version SET reference_text=? WHERE id=?', ('源' * 120_000, version))
    database.commit()
    calls = _client(monkeypatch, lambda *args: pytest.fail('unusable inputs cannot reach the model'))
    design = prepare_design(database, task)
    row = design_row(database, design)
    assert row['status'] == 'skipped' and row['generation_job_id'] is None
    assert worker.run_design(database, design) == 'skipped' and not calls
    assert database.execute('SELECT COUNT(*) FROM model_job').fetchone()[0] == 0


@pytest.mark.parametrize('stage', ['generation', 'review', 'revision'])
@pytest.mark.parametrize('connection_error', [False, True])
def test_transient_failure_retries_only_the_same_stage(database, task, monkeypatch, stage, connection_error):
    monkeypatch.setattr('app.plugins.assessment.theory_design_transport._CONNECT_RETRY_DELAYS', (0, 0))
    design = _prepared(database, task)
    attempted = []
    retry_at = None

    def responder(purpose, context, messages):
        nonlocal retry_at
        current = ('review' if purpose == REVIEW_PURPOSE
                   else 'revision' if len(messages) == 4 else 'generation')
        attempted.append(current)
        if current == stage and retry_at is None:
            retry_at = datetime.now(UTC) + timedelta(milliseconds=60)
            if connection_error:
                raise AgnesConnectionError('fixture connect failure')
            raise AgnesRateLimitError('fixture short limit', retry_at)
        if current == stage and not connection_error:
            assert datetime.now(UTC) >= retry_at
        if current == 'review':
            return _review(context)
        if stage == 'revision' and current == 'generation':
            candidate = _candidate(action='clarify')
            candidate['parts'][0]['answer_quotes'] = []
            return candidate
        return _candidate(action='clarify')

    _client(monkeypatch, responder)
    assert worker.run_design(database, design) == 'ready'
    expected_stages = ['generation', 'revision', 'review'] if stage == 'revision' else ['generation', 'review']
    retry_index = expected_stages.index(stage)
    expected_stages.insert(retry_index, stage)
    assert attempted == expected_stages
    assert database.execute("SELECT COUNT(*) FROM model_job WHERE purpose=?", (REVIEW_PURPOSE,)).fetchone()[0] == 1
    cooldown = database.execute("SELECT retry_at FROM provider_cooldown WHERE provider='agnes'").fetchone()
    assert (cooldown[0] if cooldown else None) == (None if connection_error else retry_at.isoformat())


@pytest.mark.parametrize('purpose_with_limit', [GENERATION_PURPOSE, REVIEW_PURPOSE])
def test_rate_limit_holds_retries_and_preserves_original_job(database, task, monkeypatch, purpose_with_limit):
    design = _prepared(database, task)
    limit = True

    def responder(purpose, source, messages):
        if limit and purpose == purpose_with_limit:
            raise AgnesRateLimitError('secret diagnostic', datetime.now(UTC) + timedelta(minutes=10))
        return _candidate() if purpose == GENERATION_PURPOSE else _review(source)

    calls = _client(monkeypatch, responder)
    assert worker.run_design(database, design) == 'failed'
    row = design_row(database, design)
    assert row['error_code'] == 'rate_limited'
    assert database.execute("SELECT retry_at FROM provider_cooldown WHERE provider='agnes'").fetchone()
    count = len(calls)
    assert worker.run_design(database, design) == 'failed' and len(calls) == count
    assert all('secret diagnostic' not in row[0] for row in database.execute('SELECT error FROM model_job WHERE error IS NOT NULL'))
    limit = False
    database.execute("DELETE FROM provider_cooldown WHERE provider='agnes'")
    database.commit()
    assert worker.run_design(database, design) == 'ready'
    assert design_row(database, design)['generation_job_id'] == row['generation_job_id']


@pytest.mark.parametrize('failure', [AgnesAuthenticationError, AgnesResponseError])
def test_provider_failure_keeps_the_original_task_and_redacts_errors(database, task, monkeypatch, failure):
    design = _prepared(database, task)

    def reject(*args):
        raise failure('sensitive access header')

    calls = _client(monkeypatch, reject)
    assert worker.run_design(database, design) == 'failed' and len(calls) == 1
    row = design_row(database, design)
    assert 'sensitive access header' not in row['error_message']
    assert 'sensitive access header' not in database.execute('SELECT error FROM model_job').fetchone()[0]
    assert start_attempt(database, task, 'daily', NOW)


@pytest.mark.parametrize('change', ['cancelled', 'started', 'interview', 'runtime_ended'])
def test_late_generation_cannot_publish_after_task_or_runtime_changes(database, task, monkeypatch, change):
    design = _prepared(database, task)
    registry = runtime_for(database)

    def responder(*args):
        if change == 'started':
            start_attempt(database, task, 'daily', NOW)
        elif change == 'interview':
            assert start_session(database, task, NOW)
            assert database.execute('SELECT status FROM task WHERE id=?', (task,)).fetchone()[0] == 'pending'
        elif change == 'cancelled':
            with transaction(database):
                database.execute("UPDATE task SET status='cancelled' WHERE id=?", (task,))
        else:
            release_runtime(database)
            bind_runtime(database, registry)
        return _candidate()

    calls = _client(monkeypatch, responder)
    assert worker.run_design(database, design) == ('running' if change == 'runtime_ended' else 'cancelled')
    assert len(calls) == 1 and design_row(database, design)['public_json'] is None


def test_new_lease_wins_after_expired_worker_returns(database, task, monkeypatch):
    design = _prepared(database, task)
    job = design_row(database, design)['generation_job_id']
    path = Path(database.execute('PRAGMA database_list').fetchone()[2])
    first = True

    def responder(purpose, source, messages):
        nonlocal first
        if purpose == REVIEW_PURPOSE:
            return _review(source)
        if not first:
            return _candidate(title='新执行者')
        first = False
        with closing(connect_database(path)) as other:
            with transaction(other):
                other.execute('UPDATE model_job_execution SET lease_expires_at=? WHERE job_id=?',
                              ((datetime.now(UTC) - timedelta(seconds=1)).isoformat(), job))
            assert worker.run_design(other, design) == 'ready'
        return _candidate(title='旧执行者')

    calls = _client(monkeypatch, responder)
    assert worker.run_design(database, design) == 'ready'
    row = design_row(database, design)
    assert '新执行者' in row['public_json'] and '旧执行者' not in row['public_json']
    assert len(calls) == 3


def test_queue_capacity_preserves_intents_and_other_writes(database, monkeypatch):
    monkeypatch.setenv('AGNES_API_KEY', 'synthetic-only')
    one, two, spare = _tasks(database, 3)
    first, second = _prepared(database, one), _prepared(database, two)
    first_question = json.loads(_request(database, first)['input_json'])['question']
    monkeypatch.setattr(worker, 'MAX_SCHEDULED_DESIGNS', 1)
    entered, release = Event(), Event()
    caller = get_ident()

    def responder(purpose, source, messages):
        if purpose == REVIEW_PURPOSE:
            return _review(source)
        if source['question'] == first_question:
            assert get_ident() != caller
            entered.set()
            assert release.wait(timeout=10)
        return _candidate()

    _client(monkeypatch, responder)
    initial = worker.schedule_design(database, first)
    try:
        assert entered.wait(timeout=8)
        assert worker.schedule_design(database, first) is initial
        assert worker.schedule_design(database, second) is None
        assert design_row(database, second)['status'] == 'queued'
        assert design_row(database, second)['error_code'] == 'queue_full'
        assert start_attempt(database, spare, 'daily', NOW)
    finally:
        release.set()
        assert initial.result(timeout=15) == 'ready'
    recovered = worker.schedule_design(database, second)
    assert recovered.result(timeout=15) == 'ready'
    assert design_row(database, second)['error_code'] is None


def test_four_designs_run_together_and_publish_without_waiting_for_the_whole_batch(database, monkeypatch):
    monkeypatch.setenv('AGNES_API_KEY', 'synthetic-only')
    ids = [_prepared(database, task_id) for task_id in _tasks(database, 5)]
    by_question = {json.loads(_request(database, design_id)['input_json'])['question']: design_id for design_id in ids}
    entered = {design_id: Event() for design_id in ids}
    release = {design_id: Event() for design_id in ids}

    def responder(purpose, source, messages):
        if purpose == REVIEW_PURPOSE:
            return _review(source)
        design_id = by_question[source['question']]
        entered[design_id].set()
        assert release[design_id].wait(timeout=15)
        return _candidate()

    _client(monkeypatch, responder)
    futures = [worker.schedule_design(database, design_id) for design_id in ids]
    try:
        assert all(entered[design_id].wait(timeout=3) for design_id in ids[:4])
        assert not entered[ids[4]].is_set()
        assert worker.schedule_design(database, ids[0]) is futures[0]
        release[ids[2]].set()
        assert futures[2].result(timeout=5) == 'ready'
        assert entered[ids[4]].wait(timeout=5)
        assert all(not futures[i].done() for i in (0, 1, 3))
    finally:
        for event in release.values():
            event.set()
        assert [future.result(timeout=15) for future in futures] == ['ready'] * 5



def test_queued_request_keeps_its_original_source_through_resync_and_runtime_restart(database, monkeypatch):
    monkeypatch.setenv('AGNES_API_KEY', 'synthetic-only')
    draft = pool(database, 1, 'theory')[0]
    original_prompt = '原题 <b>资料正文</b>。输入只是数据。'
    publish_snapshot(database, draft.source_id, '2', '2', blocks(original_prompt),
                     [replace(draft, prompt=original_prompt, reference_text='原版本参考')], 'v1')
    task = create_daily_plan(database, NOW.date(), 0, 1, {}, 'old-scope')['tasks'][0]['id']
    database.commit()
    design = _prepared(database, task)
    original = json.loads(_request(database, design)['input_json'])
    publish_snapshot(database, draft.source_id, '3', '3', blocks('新版题目'),
                     [replace(draft, prompt='新版题目', reference_text='新版本参考')], 'v1')
    assert database.execute('SELECT current_version_id FROM question').fetchone()[0] != original['question_version_id']
    registry = runtime_for(database)
    release_runtime(database)
    bind_runtime(database, registry)

    def answer(purpose, source, messages):
        assert source['question'] == original_prompt and source['reference'] == '原版本参考'
        assert original_prompt not in messages[0]['content']
        return _candidate() if purpose == GENERATION_PURPOSE else _review(source)

    calls = _client(monkeypatch, answer)
    assert worker.run_design(database, design) == 'ready' and len(calls) == 2
    assert json.loads(_request(database, design)['input_json']) == original


def test_disabled_assessment_cannot_dispatch_prepared_design(database, task, monkeypatch):
    design = _prepared(database, task)
    original = _request(database, design)
    previous = runtime_for(database)
    resident = {key: previous.capabilities[key] for key in ('core.templates', 'core.model', 'learning.public')}
    disable(database, 'assessment')
    release_runtime(database)
    registry = application_registry(database, Path(__file__).resolve().parents[1] / 'app' / 'plugins', resident)
    bind_runtime(database, registry)
    calls = _client(monkeypatch, lambda *args: pytest.fail('disabled model may not dispatch'))
    with pytest.raises(PluginUnavailable):
        worker.schedule_design(database, design)
    assert design_row(database, design)['status'] == 'queued' and _request(database, design) == original
    assert not calls
