import json
import logging
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.core.model_jobs import ModelJobError, _claim_job
from app.learning.interview import add_turn
from app.learning.interview_assessment import assess_code
from app.main import app
from app.plugins.knowledge_interview.interview_setup import prepare_direction, prepare_interview
from app.storage.dependencies import get_database
from tests.learning_fixtures import seed_question

HEADERS = {'X-Requested-With': 'learning-practice', 'Idempotency-Key': 'flow-recovery'}


@pytest.mark.parametrize('busy,cooldown,state,status', [
    (False, False, 'failed', 409), (True, False, 'pending', 409), (False, True, 'pending', 429),
])
def test_model_error_exposes_definite_failure_vs_recoverable_request(monkeypatch, busy, cooldown, state, status):
    def fail(*args, **kwargs):
        raise ModelJobError('fixture failure', datetime.now(UTC)+timedelta(minutes=1) if cooldown else None, in_progress=busy)
    monkeypatch.setattr('app.plugins.knowledge_interview.model_api.run_module_job', fail)
    with TestClient(app) as client:
        response = client.post('/api/interviews/example/generate/followup', headers=HEADERS)
    assert response.status_code == status
    assert response.json() == {'detail': 'fixture failure', 'request_state': state}


def test_failed_opening_is_explicit_even_with_http_502(monkeypatch):
    def fail(*args, **kwargs):
        raise ModelJobError('未生成完整问题与答案')
    monkeypatch.setattr('app.plugins.knowledge_interview.interview_setup.prepare_direction', fail)
    with TestClient(app) as client:
        response = client.post('/api/interviews/direction', headers=HEADERS,
                               json={'mode':'opening', 'direction':'工具调用恢复', 'job_focus':'', 'avoid':[]})
    assert response.status_code == 502
    assert response.json()['request_state'] == 'failed'


def test_busy_lease_does_not_run_or_clear_existing_request(database):
    now = datetime.now(UTC).isoformat()
    database.execute("INSERT INTO model_job(id,business_key,purpose,status,retry_count,error,next_retry_at,result_id,created_at,updated_at,owner_plugin_id) VALUES ('busy','busy','theory_evaluation','running',0,NULL,NULL,NULL,?,?,'assessment')", (now, now))
    database.commit()
    with pytest.raises(ModelJobError) as error:
        _claim_job(database, 'busy')
    assert error.value.in_progress
    assert database.execute("SELECT status FROM model_job WHERE id='busy'").fetchone()[0] == 'running'


def test_code_assessment_page_restores_result_and_disables_resubmission(database):
    question_id = seed_question(database, 'code')
    session = prepare_interview(database, question_id, '', '', 'setup')
    now = datetime.now(UTC)
    add_turn(database, session['session_id'], 'user', '我的解题思路', now, 'answer')
    result = assess_code(database, session['session_id'], 'cannot_solve', '', 'assessment')
    assert assess_code(database, session['session_id'], 'cannot_solve', '', 'assessment') == result
    app.dependency_overrides[get_database] = lambda: database
    try:
        with TestClient(app) as client:
            page = client.get('/interview/'+session['session_id'])
        assert page.status_code == 200
        assert '已记录不会做，并加入复习库。' in page.text
        assert 'data-interview-code="can_solve" disabled' in page.text
        assert 'data-interview-code="cannot_solve" disabled' in page.text
    finally:
        app.dependency_overrides.clear()


def test_overlong_suggestions_are_regenerated_once_and_original_is_retained(database):
    replies = iter([{'directions':['a'*101,'b','c']}, {'directions':['并发控制','工具恢复','检索评估']}])
    calls = []
    def complete(messages, **kwargs):
        calls.append(messages)
        return SimpleNamespace(content=json.dumps(next(replies)), model='fixture')
    result = prepare_direction(database, 'suggest', '', 'Agent', [], 'repair-once', SimpleNamespace(complete=complete))
    assert result == {'directions':['并发控制','工具恢复','检索评估']}
    assert len(calls) == 2
    config = json.loads(database.execute('SELECT config_json FROM model_request').fetchone()[0])
    assert 'a'*101 in config['format_repair']['rejected_response']


def test_suggestion_repair_is_bounded_and_never_creates_questions(database):
    calls = []
    def complete(messages, **kwargs):
        calls.append(messages)
        return SimpleNamespace(content='{}', model='fixture')
    with pytest.raises(ModelJobError):
        prepare_direction(database, 'suggest', '', '', [], 'still-invalid', SimpleNamespace(complete=complete))
    assert len(calls) == 2
    assert database.execute('SELECT COUNT(*) FROM question').fetchone()[0] == 0


@pytest.mark.parametrize('outcome', ['valid', 'repaired', 'invalid_twice'])
@pytest.mark.parametrize(('module', 'instruction'), [
    ('interview_preparation', (
        '上次方向列表未通过格式校验：模型没有返回三个不同的方向，请重试。'
        '请重新输出三个不同的简短方向标题，每个8至30字，不附解释。'
        '严格符合原 job_focus 并避开 avoid，只输出 {"directions":["标题1","标题2","标题3"]}。'
    )),
    ('interview_feedback', (
        '总结证据校验失败：面试总结需要引用你的实际回答，不能只给无依据的评价。'
        '重新检查每条原话的 role，必须来自 user。面试官给出的解释不能算学生会了。'
        '只输出原协议 JSON，不编造引文；自我修正引用前后两次用户回答。'
    )),
    ('daily_reflection', (
        '修正复盘输出：模型复盘缺少正文。只输出原协议要求的 content 与 covered_ids；'
        '正文用题目名称，不含内部ID，JSON解析后使用实际换行。代码自评不会是已知薄弱点，不是待评价。'
        '尚未回答的追问只能说未检验。依据输入已知事实，不复制模型旧总结，不推断未提交的实现。'
    )),
], ids=['preparation', 'feedback', 'reflection'])
def test_module_repair_preserves_frozen_request_and_publication(
    database, caplog, module, instruction, outcome,
):
    from app.core.model_execution import run_module_job
    from app.learning.learning_clock import local_today
    from tests.interview_fixtures import feedback_json

    if module != 'interview_preparation':
        question = seed_question(database, 'theory')
        session = prepare_interview(database, question, '', '', 'setup-repair')['session_id']
        turn = add_turn(database, session, 'user', '实际回答', datetime.now(UTC), 'answer-repair')
    if module == 'interview_preparation':
        valid_reply = json.dumps({'directions': ['工具恢复', '并发控制', '检索评估']}, ensure_ascii=False)
    elif module == 'daily_reflection':
        valid_reply = json.dumps({'content': '练习了理论题。', 'covered_ids': [turn]}, ensure_ascii=False)
    rejected = '{"未知": "原始输出"}'
    rejected_again = '{"未知": "再次无效"}'
    calls = []

    def request_state():
        return database.execute(
            'SELECT j.status,j.result_id,r.config_json,r.input_json,r.prompt_hash,'
            'r.response_text,r.response_model FROM model_job j '
            'JOIN model_request r ON r.job_id=j.id WHERE r.module=?', (module,),
        ).fetchone()

    def complete(messages, *, max_tokens):
        assert not database.in_transaction
        row = request_state()
        if not calls:
            original = json.loads(row['config_json'])
            assert 'format_repair' not in original
            assert messages == [{'role': 'system', 'content': original['system_prompt']},
                                {'role': 'user', 'content': row['input_json']}]
            assert max_tokens == original['max_tokens']
        else:
            original_messages, original_config, first = calls[0]
            assert len(calls) == 1
            assert messages == [*original_messages, {'role': 'assistant', 'content': rejected},
                                {'role': 'user', 'content': instruction}]
            assert max_tokens == original_config['max_tokens']
            assert row['result_id'] is None
            assert row['response_text'] == rejected
            assert row['response_model'] == 'first-call'
            assert (row['input_json'], row['prompt_hash']) == (first['input_json'], first['prompt_hash'])
            expected = {**original_config, 'format_repair': {
                'rejected_response': rejected, 'instruction': instruction, 'max_tokens': max_tokens,
            }}
            assert row['config_json'] == json.dumps(expected, ensure_ascii=False)
        calls.append((messages, json.loads(row['config_json']), row))
        if outcome == 'valid' or (len(calls) == 2 and outcome == 'repaired'):
            content = feedback_json(messages) if module == 'interview_feedback' else valid_reply
        else:
            content = rejected if len(calls) == 1 else rejected_again
        return SimpleNamespace(content=content, model='first-call' if len(calls) == 1 else 'repair-call')

    def run():
        if module == 'interview_preparation':
            return prepare_direction(database, 'suggest', '', 'Agent', [], 'repair-contract', model)
        target = session if module == 'interview_feedback' else local_today().isoformat()
        return run_module_job(database, module, target, 'repair-contract', model)

    model = SimpleNamespace(complete_json=complete)
    with caplog.at_level(logging.INFO, logger='learning.model_job'):
        if outcome == 'invalid_twice':
            with pytest.raises(ModelJobError):
                run()
        else:
            run()

    row = request_state()
    assert len(calls) == (1 if outcome == 'valid' else 2)
    assert row['config_json'] == calls[-1][2]['config_json']
    assert (row['input_json'], row['prompt_hash']) == (calls[0][2]['input_json'], calls[0][2]['prompt_hash'])
    events = [json.loads(message.removeprefix('model_job ')) for message in caplog.messages
              if message.startswith('model_job ')]
    stages = ['claim', 'call']
    if outcome != 'valid':
        stages.append('repair')
        assert events[2]['module'] == module
        assert events[2]['model'] == 'repair-call'
    if outcome == 'invalid_twice':
        assert row['status'] == 'failed' and row['result_id'] is None
        assert row['response_text'] == rejected
        assert row['response_model'] == 'first-call'
        assert database.execute("SELECT COUNT(*) FROM reflection WHERE author='model'").fetchone()[0] == 0
        assert database.execute("SELECT COUNT(*) FROM interview_turn WHERE role='assistant'").fetchone()[0] == 0
        stages.append('fail')
    else:
        assert row['status'] == 'complete' and row['result_id']
        assert row['response_model'] == ('first-call' if outcome == 'valid' else 'repair-call')
        stages.append('adopt')
    assert [event['stage'] for event in events] == stages


def test_reflection_uses_primary_dialogue_and_explicit_code_assessment(database):
    from app.core.model_execution import run_module_job
    from app.learning.learning_clock import local_today
    from app.plugins.reflection.context import reflection_context
    from tests.interview_fixtures import feedback_json
    question_id = seed_question(database, 'code')
    session = prepare_interview(database, question_id, '', '', 'reflection-setup')['session_id']
    add_turn(database, session, 'user', '需要练习', datetime.now(UTC), 'reflection-answer')
    assess_code(database, session, 'cannot_solve', '我未找到解法', 'reflection-assessment')
    model = SimpleNamespace(complete=lambda messages, **k:SimpleNamespace(content=feedback_json(messages,'MODEL SUMMARY MUST NOT BECOME PRIMARY EVIDENCE'), model='fixture'))
    run_module_job(database, 'interview_feedback', session, 'feedback-context', model)
    context = reflection_context(database, local_today())
    assert 'MODEL SUMMARY' not in json.dumps(context)
    assert context['wrong_answers'][0]['assessment_status'] == '自评不会，已知薄弱点'
    assert context['wrong_answers'][0]['note'] == '我未找到解法'


def test_reflection_repairs_internal_ids_and_literal_newlines_before_saving(database):
    from app.core.model_execution import run_module_job
    from app.learning.learning_clock import local_today
    question_id = seed_question(database, 'theory')
    session = prepare_interview(database, question_id, '', '', 'reflection-format')['session_id']
    turn = add_turn(database, session, 'user', '我的实际回答', datetime.now(UTC), 'reflection-turn')
    outputs = iter([{'content':turn+'\\n一段不可读的复盘', 'covered_ids':[turn]},
                    {'content':'今天练习了理论题。\n下一次补充解释。', 'covered_ids':[turn]}])
    fake = SimpleNamespace(complete=lambda *a, **k:SimpleNamespace(content=json.dumps(next(outputs)), model='fixture'))
    result = run_module_job(database, 'daily_reflection', local_today().isoformat(), 'reflection-clean', fake)
    assert result['content'] == '今天练习了理论题。\n下一次补充解释。'
    assert database.execute("SELECT COUNT(*) FROM reflection WHERE author='model'").fetchone()[0] == 1


def test_generated_reference_is_not_used_as_an_authoritative_feedback_rubric(database):
    from app.plugins.knowledge_interview.context import interview_context
    session = prepare_interview(database, None, '怎样设计工具超时？', '', 'generated-opening', '尚未人工核实的模型参考')['session_id']
    add_turn(database, session, 'user', '应区分超时和确定失败', datetime.now(UTC), 'generated-answer')
    context = interview_context(database, session, 'interview_feedback')
    assert context['reference'] is None
    assert context['turns'][0]['content'] == '应区分超时和确定失败'


def test_unanswered_followups_are_matched_within_the_same_session():
    from app.learning.dialogue_evidence import unanswered_questions
    turns = [{'id':'question-a', 'session_id':'a', 'role':'assistant'},
             {'id':'question-b', 'session_id':'b', 'role':'assistant'},
             {'id':'answer-a', 'session_id':'a', 'role':'user'},
             {'id':'question-a2', 'session_id':'a', 'role':'assistant'}]
    assert unanswered_questions(turns) == ['question-b', 'question-a2']
