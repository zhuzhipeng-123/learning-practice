import json
from contextlib import closing
from datetime import timedelta
from threading import Event
from time import monotonic, sleep

import pytest
from fastapi.testclient import TestClient

from app.adapters.agnes import AgnesReply
from app.core import model_execution
from app.learning.interview import start_session
from app.learning.learning_clock import local_today
from app.main import app
from app.plugins.assessment.plugin import AssessmentAPI
from app.plugins.assessment.theory_design_prompts import GENERATION_PURPOSE, REVIEW_PURPOSE
from app.plugins.free_practice.free_batches import run_batch
from app.plugins.today.tasks import create_daily_plan
from app.storage.database import connect_database
from tests.helpers import HEADERS, disable
from tests.learning_fixtures import NOW, pool


@pytest.fixture
def client_env(monkeypatch):
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources', list)
    monkeypatch.setenv('AGNES_API_KEY', 'p4-local-only')
    monkeypatch.setenv('LEARNING_THEORY_DESIGN_ENABLED', '1')


def _seed(kind, count):
    with closing(connect_database(app.state.database_path)) as database:
        pool(database, count, kind)
        database.commit()


def _headers(key):
    return {**HEADERS, 'Idempotency-Key': key}


def _daily(*, code=0, theory=1, fresh=True):
    return {'plan_date': local_today().isoformat(), 'code_target': code,
            'theory_target': theory, 'fresh_batch': fresh, 'old_percent': 20}


def _status(client, task):
    response = client.get(f'/api/tasks/{task}/theory-design')
    assert response.status_code == 200
    assert response.headers['cache-control'] == 'no-store'
    return response.json()


def _retry(client, task, design, key):
    return client.post(f'/api/tasks/{task}/theory-design/retry', headers=_headers(key),
                       json={'expected_design_id': design})


def _until_status(client, task, target):
    end = monotonic() + 8
    while monotonic() < end:
        value = _status(client, task)
        if value['status'] == target:
            return value
        sleep(0.015)
    pytest.fail(f'Expected {target}, saw {_status(client, task)["status"]}')


def _models(monkeypatch, *, entered=None, release=None, fail=None, keep=False):
    calls = []

    class Model:
        def __init__(self, config):
            self.purpose = config['module']

        def complete(self, messages, max_tokens):
            data = json.loads(messages[1]['content'])
            calls.append(self.purpose)
            if self.purpose == 'practice_selection':
                payload = {'question_ids': [item['id'] for item in data['questions']]}
            elif self.purpose == 'practice_generation':
                payload = {'questions': [
                    {'base_question_id': item['id'], 'prompt': '变种题：' + item['prompt'],
                     'reference_text': '变种参考资料'} for item in data['questions']
                ]}
            elif self.purpose == GENERATION_PURPOSE:
                if keep:
                    return AgnesReply(json.dumps(keep, ensure_ascii=False), 'synthetic', None)
                if entered:
                    entered.set()
                    assert release.wait(timeout=10)
                if fail and fail[0]:
                    return AgnesReply('{', 'synthetic', None)
                payload = {'format_version': 1, 'action': 'clarify',
                           'shared_context': '', 'scope_note': '', 'claimed_coverage': 'full',
                           'issues': [], 'parts': [
                               {'key': 'p1', 'question': '澄清后的问题：' + data['question'], 'source_points': ['测试原考点'],
                                'evidence_refs': [], 'clarification': '私有澄清',
                                'hint': '私有提示', 'explanation': '私有讲解',
                                'conditions': [], 'answer_quotes': [data['reference'].strip()[:20]]}
                           ]}
            else:
                assert self.purpose == REVIEW_PURPOSE
                payload = {'format_version': 1, 'coverage': 'full', 'uncovered_points': [], 'group_issues': [],
                           'parts': [{'part_key': 'p1', 'issues': [], 'clarity': 'pass',
                                      'question_answer_match': 'pass', 'source_support': 'pass',
                                      'factual_consistency': 'pass', 'no_answer_leak': 'pass',
                                      'clarification_safe': 'pass', 'conditions_preserved': 'pass',
                                      'source_quotes': [data['reference'].strip()[:20]], 'answer_refs': [1]}]}
            return AgnesReply(json.dumps(payload, ensure_ascii=False), 'synthetic', None)

    monkeypatch.setattr(model_execution, 'client_for_config', Model)
    return calls


@pytest.mark.parametrize('fields', [{}, {'scope_note': '参考足以覆盖原题', 'parts': []}])
def test_keep_uses_original_form_after_one_model_call(client_env, monkeypatch, fields):
    calls = _models(monkeypatch, keep={'format_version': 1, 'action': 'keep', **fields})
    with TestClient(app) as client:
        _seed('theory', 1)
        result = client.post('/api/plans', headers=_headers('keep-original'), json=_daily()).json()
        task, = result['task_ids']
        state = _until_status(client, task, 'skipped')
        assert state['error_code'] == 'original_kept' and state['public'] is None and not state['can_retry']
        response = client.get(f'/practice/{task}')
        assert response.status_code == 200 and 'id="answer"' in response.text
        assert '参考足以覆盖原题' not in response.text
        assert 'id="theory-design"' not in response.text and 'id="theory-original"' not in response.text
        assert client.post(f'/api/tasks/{task}/attempts', headers=HEADERS,
                           json={'entry_mode': 'daily', 'started_at': NOW.isoformat()}).status_code == 200
        assert _status(client, task)['presentation'] == 'original'
        assert calls == [GENERATION_PURPOSE]


def test_original_with_answer_is_collapsed_even_when_model_attempt_fails(client_env, monkeypatch):
    original = '为什么先确认幂等键再落库（否则重试会重复写入）'
    _models(monkeypatch, keep={'format_version': 1, 'action': 'keep'})
    with TestClient(app) as client:
        _seed('theory', 1)
        with closing(connect_database(app.state.database_path)) as database:
            database.execute('UPDATE question_version SET prompt=?', (original,))
            database.commit()
        response = client.post('/api/plans', headers=_headers('fold-original-answer'), json=_daily())
        task, = response.json()['task_ids']
        _until_status(client, task, 'failed')
        homepage = client.get('/').text
        assert '为什么先确认幂等键再落库' in homepage and '否则重试会重复写入' not in homepage
        page = client.get(f'/practice/{task}').text
        details = page.split('<details id="theory-original"', 1)[1].split('</details>', 1)[0]
        opening, content = details.split('>', 1)
        assert 'open' not in opening and '否则重试会重复写入' not in content.split('</summary>', 1)[0]
        assert original in content
        assert '查看原题不会改变本次评价' in content
        stamp = NOW.isoformat()
        assert client.post(f'/api/tasks/{task}/attempts', headers=HEADERS,
                           json={'entry_mode': 'daily', 'started_at': stamp}).status_code == 200
        response = client.post(f'/api/tasks/{task}/theory-submit', headers=_headers('answer-after-original'),
                               json={'entry_mode': 'daily', 'submitted_at': stamp, 'answer_text': '正常作答'})
        assert response.status_code == 200, response.text
        with closing(connect_database(app.state.database_path)) as database:
            assert database.execute('SELECT answer_exposed_at,answer_text FROM attempt WHERE task_id=?',
                                    (task,)).fetchone()[:] == (None, '正常作答')


def test_mixed_daily_confirmation_keeps_receipt_and_allows_code_while_theory_runs(client_env, monkeypatch):
    entered, release = Event(), Event()
    calls = _models(monkeypatch, entered=entered, release=release)
    actual_schedule = AssessmentAPI.schedule_design
    confirmed = []

    def observe_commit(connection, design_id):
        assert not connection.in_transaction
        with closing(connect_database(app.state.database_path)) as reopened:
            assert reopened.execute("SELECT 1 FROM idempotency_record WHERE request_key='mix-daily'").fetchone()
            assert reopened.execute('SELECT 1 FROM theory_task_design WHERE id=?', (design_id,)).fetchone()
        confirmed.append(design_id)
        return actual_schedule(connection, design_id)

    monkeypatch.setattr(AssessmentAPI, 'schedule_design', staticmethod(observe_commit))
    with TestClient(app) as client:
        _seed('theory', 1)
        _seed('code', 1)
        request = _daily(code=1)
        response = client.post('/api/plans', headers=_headers('mix-daily'), json=request)
        assert response.status_code == 200, response.text
        result = response.json()
        assert len(result['task_ids']) == 2 and result['old_percent'] == 20
        try:
            assert entered.wait(timeout=8)
            with closing(connect_database(app.state.database_path)) as database:
                ids = dict(database.execute('SELECT q.question_type,t.id FROM task t JOIN question q ON q.id=t.question_id'))
                assert database.execute('SELECT COUNT(*) FROM theory_task_design').fetchone()[0] == 1
                assert database.execute('SELECT COUNT(*) FROM model_job').fetchone()[0] == 1
                database.execute('UPDATE task SET created_at=? WHERE id=?', ('2000-01-01T00:00:00+00:00', ids['theory']))
                database.commit()
            assert _status(client, ids['code'])['status'] == 'original'
            assert _status(client, ids['theory'])['public'] is None
            homepage = client.get('/').text
            focus = homepage.split('id="plan-progress"', 1)[1].split('</section>', 1)[0]
            assert f'/practice/{ids["code"]}' in focus
            assert '八股问法正在后台整理' in homepage
            assert 'data-design-pending' in homepage
            stamp = '2026-11-11T13:00:00+00:00'
            assert client.post(f'/api/tasks/{ids["code"]}/attempts', headers=HEADERS,
                               json={'entry_mode': 'daily', 'started_at': stamp}).status_code == 200
            score = client.post(f'/api/tasks/{ids["code"]}/code-submit', headers=_headers('parallel-code'),
                                json={'entry_mode': 'daily', 'submitted_at': stamp, 'code_self_result': 'can_solve'})
            assert score.status_code == 200, score.text
        finally:
            release.set()
        ready = _until_status(client, ids['theory'], 'ready')
        assert 'data-theory-background role="status" hidden>' in client.get('/').text
        assert len(confirmed) == 1
        assert '私有' not in json.dumps(ready, ensure_ascii=False)
        assert set(ready['public']['parts'][0]) == {'key', 'question'}
        assert client.post('/api/plans', headers=_headers('mix-daily'), json=request).json() == result
        assert calls == [GENERATION_PURPOSE, REVIEW_PURPOSE]
        tomorrow = local_today() + timedelta(days=1)
        monkeypatch.setattr('app.plugins.today.current_practice.local_today', lambda: tomorrow)
        for path in ('/api/practice/current', '/api/free-practice/state', '/api/tasks/unknown/theory-design'):
            response = client.get(path)
            assert response.status_code in {200, 404}
        assert _status(client, ids['theory']) == ready
        assert calls == [GENERATION_PURPOSE, REVIEW_PURPOSE]


@pytest.mark.parametrize('kind', ['direct', 'batch'])
@pytest.mark.parametrize('mode', ['random', 'topic'])
def test_free_confirmation_paths_preserve_shortage_and_replay(client_env, monkeypatch, kind, mode):
    calls = _models(monkeypatch)
    monkeypatch.setattr('app.plugins.free_practice.free_batches.schedule_batch', lambda *args, **kwargs: None)
    with TestClient(app) as client:
        _seed('theory', 1)
        path = '/api/free-practice' + ('/batches' if kind == 'batch' else '')
        body = {'question_type': 'theory', 'question_source': 'original', 'count': 2,
                'mode': mode, 'theme': '测试范围' if mode == 'topic' else ''}
        response = client.post(path, headers=_headers('free-confirm'), json=body)
        assert response.status_code == 200, response.text
        result = response.json()
        if kind == 'batch':
            batch_id = result['id']
            duplicate = client.post(path, headers=_headers('free-active-duplicate'), json=body)
            assert duplicate.json()['id'] == batch_id and duplicate.json()['reused_active']
            run_batch(app.state.database_path, batch_id)
            result = client.get(f'/api/free-practice/batches/{batch_id}').json()['result']
        task = result['task_ids'][0]
        assert result['added'] == 1 and result['missing'] == 1
        _until_status(client, task, 'ready')
        replay = client.post(path, headers=_headers('free-confirm'), json=body).json()
        assert (replay['result'] if kind == 'batch' else replay)['task_ids'] == [task]
        assert calls.count(GENERATION_PURPOSE) == calls.count(REVIEW_PURPOSE) == 1
        assert calls.count('practice_selection') == (1 if mode == 'topic' else 0)


def test_legacy_create_fill_and_edit_only_prepare_new_allocations(client_env, monkeypatch):
    calls = _models(monkeypatch)
    with TestClient(app) as client:
        legacy = client.post('/api/plans', headers=_headers('legacy'), json=_daily(fresh=False)).json()
        assert legacy['tasks'] == []
        _seed('theory', 2)
        path = '/api/plans/' + legacy['plan_id']
        filled = client.post(path + '/fill', headers=HEADERS).json()
        first = filled['tasks'][0]['id']
        _until_status(client, first, 'ready')
        result = client.put(path, headers=_headers('edit'), json=_daily(theory=2, fresh=False)).json()
        second, = {task['id'] for task in result['tasks']} - {first}
        _until_status(client, second, 'ready')
        assert calls == [GENERATION_PURPOSE, REVIEW_PURPOSE] * 2
        assert client.put(path, headers=_headers('edit'), json=_daily(theory=2, fresh=False)).json() == result
        assert calls == [GENERATION_PURPOSE, REVIEW_PURPOSE] * 2


def test_restart_and_retry_reuse_the_frozen_job_even_if_first_retry_fails(client_env, monkeypatch):
    fail = [True]
    calls = _models(monkeypatch, fail=fail)
    with monkeypatch.context() as interrupted:
        interrupted.setattr(AssessmentAPI, 'schedule_design', staticmethod(lambda *_: None))
        with TestClient(app) as client:
            _seed('theory', 1)
            result = client.post('/api/plans', headers=_headers('before-restart'), json=_daily()).json()
            task, = result['task_ids']
            queued = _status(client, task)
            assert queued['status'] == 'queued'
            design = queued['design_id']
    with TestClient(app) as client:
        assert _status(client, task)['status'] == 'interrupted' and not calls
        assert _retry(client, task, 'different-design', 'stale-retry').status_code == 409
        assert _retry(client, task, design, 'first-retry').status_code == 200
        _until_status(client, task, 'failed')
        assert calls == [GENERATION_PURPOSE] * 2
        assert _retry(client, task, design, 'first-retry').json()['status'] == 'failed'
        assert calls == [GENERATION_PURPOSE] * 2
        fail[0] = False
        assert _retry(client, task, design, 'new-retry').status_code == 200
        ready = _until_status(client, task, 'ready')
        assert _retry(client, task, design, 'new-retry').json() == ready
        assert calls == [GENERATION_PURPOSE] * 3 + [REVIEW_PURPOSE]
        with closing(connect_database(app.state.database_path)) as database:
            assert database.execute('SELECT COUNT(*) FROM task').fetchone()[0] == 1
            assert database.execute('SELECT COUNT(*) FROM model_job WHERE purpose=?',
                                    (GENERATION_PURPOSE,)).fetchone()[0] == 1


@pytest.mark.parametrize('setting,expected', [('flag', 'original'), ('module', 'original'), ('no_model', 'skipped')])
def test_missing_model_or_disabled_workflow_leaves_original_practice(client_env, monkeypatch, setting, expected):
    calls = _models(monkeypatch)
    if setting == 'flag':
        monkeypatch.setenv('LEARNING_THEORY_DESIGN_ENABLED', '0')
    elif setting == 'no_model':
        monkeypatch.setenv('AGNES_API_KEY', '')
    else:
        # Desired plugin settings take effect at the next serving lifetime.
        with TestClient(app), closing(connect_database(app.state.database_path)) as database:
            disable(database, 'assessment')
    with TestClient(app) as client:
        _seed('theory', 1)
        result = client.post('/api/plans', headers=_headers('without-worker'), json=_daily(fresh=False)).json()
        task = result['tasks'][0]['id']
        state = _status(client, task)
        assert state['status'] == expected and not state['can_retry'] and not state['available']
        assert not calls
        monkeypatch.setenv('LEARNING_THEORY_DESIGN_ENABLED', '1')
        assert _status(client, task)['status'] == expected
        assert client.post('/api/plans', headers=_headers('without-worker'), json=_daily(fresh=False)).status_code == 200
        assert not calls



def test_precommit_failure_rolls_back_tasks_and_design_requests(client_env, monkeypatch):
    calls = _models(monkeypatch)

    def fail(connection, *args):
        assert connection.execute('SELECT COUNT(*) FROM theory_task_design').fetchone()[0] == 1
        assert connection.execute('SELECT COUNT(*) FROM model_request').fetchone()[0] == 1
        raise RuntimeError('synthetic write failure')

    monkeypatch.setattr('app.plugins.today.current_practice._save_idempotent', fail)
    with TestClient(app) as client:
        _seed('theory', 1)
        with pytest.raises(RuntimeError, match='synthetic write failure'):
            client.post('/api/plans', headers=_headers('rollback-allocation'), json=_daily())
        with closing(connect_database(app.state.database_path)) as database:
            for table in ('task', 'theory_task_design', 'model_job', 'model_request'):
                assert database.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0] == 0
        assert not calls


def test_postcommit_dispatch_failure_is_recoverable_without_reallocating(client_env, monkeypatch):
    calls = _models(monkeypatch)

    def failed(*args):
        raise RuntimeError('synthetic pool rejection')

    with TestClient(app) as client:
        _seed('theory', 1)
        with monkeypatch.context() as broken:
            broken.setattr(AssessmentAPI, 'schedule_design', staticmethod(failed))
            response = client.post('/api/plans', headers=_headers('dispatch-failure'), json=_daily())
            assert response.status_code == 200, response.text
            task, = response.json()['task_ids']
            state = _status(client, task)
            assert state['status'] == 'queued' and state['error_code'] == 'dispatch_failed'
            assert state['can_retry'] and not calls
            homepage = client.get('/').text
            assert '问法整理未完成 · 可按原题练习' in homepage and 'data-design-pending' not in homepage
        assert _retry(client, task, state['design_id'], 'dispatch-recovery').status_code == 200
        _until_status(client, task, 'ready')
        assert client.post('/api/plans', headers=_headers('dispatch-failure'), json=_daily()).json() == response.json()
        assert calls == [GENERATION_PURPOSE, REVIEW_PURPOSE]


def test_variant_interview_and_legacy_reads_do_not_create_design_intents(client_env, monkeypatch):
    calls = _models(monkeypatch)
    with TestClient(app) as client:
        _seed('theory', 2)
        with closing(connect_database(app.state.database_path)) as database:
            legacy = create_daily_plan(database, local_today(), 0, 1, {}, 'preexisting-plan')
            original = legacy['tasks'][0]['id']
            session = start_session(database, original, NOW)
            assert session
        assert _status(client, original)['status'] == 'original'
        assert client.get('/search?q=Question').status_code == 200
        assert client.post('/api/practice/restore', headers=HEADERS).status_code == 200
        assert not calls
        response = client.post('/api/free-practice', headers=_headers('theory-variant'),
                               json={'question_type': 'theory', 'question_source': 'variant', 'count': 1})
        assert response.status_code == 200, response.text
        task, = response.json()['task_ids']
        assert _status(client, task)['status'] == 'original'
        assert calls == ['practice_generation']
        with closing(connect_database(app.state.database_path)) as database:
            assert database.execute('SELECT COUNT(*) FROM theory_task_design').fetchone()[0] == 0
