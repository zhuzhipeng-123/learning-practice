import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from datetime import timedelta
from threading import Barrier

import pytest
from fastapi.testclient import TestClient

from app.learning.learning_clock import local_today
from app.learning.review import enter_review
from app.learning.sync import publish_snapshot
from app.main import app
from app.storage.database import connect_database
from tests.helpers import HEADERS
from tests.learning_fixtures import NOW
from tests.source_fixtures import blocks
from tests.theory_design_fixtures import prepared_design


@pytest.fixture
def exercise(monkeypatch):
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources', list)
    with TestClient(app) as client, closing(connect_database(app.state.database_path)) as database:
        task, other, digest, _ = prepared_design(database)
        yield client, database, task, other, digest


def _url(task, suffix):
    return f'/api/tasks/{task}/{suffix}'


def _headers(key):
    return {**HEADERS, 'Idempotency-Key': key}


def _start(client, task, digest, mode='guided'):
    body = {'entry_mode': 'daily', 'started_at': NOW.isoformat(), 'presentation': mode}
    if mode == 'guided':
        body.update(design_id='fixture-design', output_hash=digest)
    return client.post(_url(task, 'attempts'), headers=HEADERS, json=body)


def _answers(revision=1, first='答案一', second='答案二', *, second_state='answered', note='备注'):
    return {'design_id': 'fixture-design', 'expected_revision': revision, 'note': note,
            'answers': [{'part_key': 'p1', 'state': 'answered', 'answer_text': first},
                        {'part_key': 'p2', 'state': second_state, 'answer_text': second}]}


def test_binding_rejects_stale_hash_cross_task_and_changed_presentation(exercise):
    client, database, task, other, digest = exercise
    assert _start(client, task, 'a' * 64).status_code == 409
    assert _start(client, other, digest).status_code == 409
    assert database.execute('SELECT COUNT(*) FROM attempt').fetchone()[0] == 0
    accepted = _start(client, task, digest)
    assert accepted.status_code == 200
    assert _start(client, task, digest).json()['attempt_id'] == accepted.json()['attempt_id']
    assert _start(client, task, digest, 'original').status_code == 409
    draft = client.get(_url(task, 'theory-design/draft'))
    assert draft.headers['cache-control'] == 'no-store'
    assert [answer['state'] for answer in draft.json()['answers']] == ['unanswered', 'unanswered']


def test_two_concurrent_saves_from_one_revision_do_not_lose_the_winning_draft(exercise):
    client, database, task, _, digest = exercise
    assert _start(client, task, digest).status_code == 200
    route = _url(task, 'theory-design/draft')
    gate = Barrier(2)

    def write(index):
        gate.wait(timeout=4)
        return client.put(route, json=_answers(first=f'第 {index} 份'), headers=_headers(f'parallel-{index}'))

    with ThreadPoolExecutor(max_workers=2) as workers:
        results = list(workers.map(write, [1, 2]))
    assert sorted(result.status_code for result in results) == [200, 409]
    expected = next(index for index, response in enumerate(results, 1) if response.status_code == 200)
    recovered = client.get(route).json()
    assert recovered['revision'] == 2 and recovered['answers'][0]['answer_text'] == f'第 {expected} 份'
    assert database.execute('SELECT submitted_at FROM attempt').fetchone()[0] is None


def test_old_draft_receipt_is_replayed_without_overwriting_new_revision(exercise):
    client, database, task, _, digest = exercise
    assert _start(client, task, digest).status_code == 200
    route = _url(task, 'theory-design/draft')
    first = _answers()
    saved = client.put(route, json=first, headers=_headers('old-draft')).json()
    second = _answers(revision=2, first='  新草稿🙂\n原样保留  ')
    assert client.put(route, json=second, headers=_headers('new-draft')).status_code == 200
    assert client.put(route, json=first, headers=_headers('old-draft')).json() == saved
    assert client.put(route, json={**first, 'note': '不同正文'}, headers=_headers('old-draft')).status_code == 409
    with closing(connect_database(app.state.database_path)) as reopened:
        data = reopened.execute('SELECT answers_json,revision FROM theory_attempt_state').fetchone()
    assert data['revision'] == 3 and json.loads(data['answers_json']) == second['answers']
    assert not database.execute('SELECT 1 FROM model_job WHERE purpose="theory_evaluation"').fetchone()


def test_legacy_submit_cannot_bypass_guided_binding_and_final_replay_counts_once(exercise):
    client, database, task, _, digest = exercise
    assert _start(client, task, digest).status_code == 200
    old = client.post(_url(task, 'theory-submit'), headers=_headers('legacy-bypass'),
                      json={'entry_mode': 'daily', 'submitted_at': NOW.isoformat(), 'answer_text': '绕过小问'})
    assert old.status_code == 409
    bypass = client.post(_url(task, 'unable-submit'), headers=_headers('legacy-unable-bypass'),
                         json={'entry_mode': 'daily', 'submitted_at': NOW.isoformat(), 'mastery_level': 'unknown'})
    assert bypass.status_code == 409
    route = _url(task, 'theory-design/submit')
    body = _answers(second='', second_state='unable')
    accepted = client.post(route, json=body, headers=_headers('guided-final'))
    assert accepted.status_code == 200
    assert client.post(route, json=body, headers=_headers('guided-final')).json() == accepted.json()
    assert client.put(_url(task, 'theory-design/draft'), json=_answers(revision=2),
                      headers=_headers('too-late')).status_code == 409
    assert database.execute('SELECT COUNT(*) FROM attempt WHERE submitted_at IS NOT NULL').fetchone()[0] == 1
    assert database.execute("SELECT COUNT(*) FROM model_job WHERE purpose='theory_evaluation'").fetchone()[0] == 1
    answer, internal_key = database.execute(
        'SELECT a.answer_text,s.submission_key FROM attempt a JOIN theory_attempt_state s ON s.attempt_id=a.id'
    ).fetchone()
    assert answer == '[小问 1·用户回答]\n答案一\n\n[小问 2·明确不会]'
    assert internal_key not in accepted.text
    old_replay = client.post(_url(task, 'theory-submit'), headers=_headers(internal_key),
                             json={'entry_mode': 'daily', 'submitted_at': NOW.isoformat(),
                                   'answer_text': answer, 'note': body['note']})
    assert old_replay.status_code == 409



def test_simultaneous_mode_selection_accepts_exactly_one_and_reports_the_binding(exercise):
    client, database, task, _, digest = exercise
    gate = Barrier(2)

    def start(mode):
        gate.wait(timeout=4)
        return mode, _start(client, task, digest, mode)

    with ThreadPoolExecutor(max_workers=2) as workers:
        results = dict(workers.map(start, ['original', 'guided']))
    assert sorted(reply.status_code for reply in results.values()) == [200, 409]
    mode = next(mode for mode, reply in results.items() if reply.status_code == 200)
    rejected = next(reply for reply in results.values() if reply.status_code == 409)
    assert rejected.json()['presentation'] == mode
    assert database.execute('SELECT COUNT(*) FROM attempt').fetchone()[0] == 1
    assert database.execute('SELECT presentation FROM theory_attempt_state').fetchone()[0] == mode


def test_original_attempt_and_frozen_legacy_submission_keep_their_original_protocol(exercise):
    client, database, task, _, digest = exercise
    old_start = {'entry_mode': 'daily', 'started_at': NOW.isoformat()}
    first = client.post(_url(task, 'attempts'), headers=HEADERS, json=old_start)
    assert first.status_code == 200 and set(first.json()) == {'attempt_id'}
    assert _start(client, task, digest).json()['presentation'] == 'original'
    assert client.get(_url(task, 'theory-design')).json()['public'] is None
    body = {'entry_mode': 'daily', 'submitted_at': NOW.isoformat(),
            'answer_text': '  原题答案\n保留原文  ', 'note': '原备注'}
    route = _url(task, 'theory-submit')
    old = client.post(route, headers=_headers('legacy-original'), json=body)
    assert old.status_code == 200 and 'design_id' not in old.json()
    assert client.post(route, headers=_headers('legacy-original'), json=body).json() == old.json()
    assert tuple(database.execute('SELECT answer_text,note FROM attempt').fetchone()) == (body['answer_text'], body['note'])
    assert database.execute('SELECT finalized_at FROM theory_attempt_state').fetchone()[0] is None


def test_unanswered_or_invalid_part_stays_draft_and_does_not_create_learning_facts(exercise):
    client, database, task, other, digest = exercise
    assert _start(client, task, digest).status_code == 200
    draft = _url(task, 'theory-design/draft')
    final = _url(task, 'theory-design/submit')
    body = _answers(second='', second_state='unanswered')
    assert client.put(draft, headers=_headers('unfinished-draft'), json=body).status_code == 200
    body['expected_revision'] = 2
    assert client.post(final, headers=_headers('unfinished-final'), json=body).status_code == 422
    unknown = _answers(revision=2)
    unknown['answers'][1]['part_key'] = 'p3'
    assert client.put(draft, headers=_headers('different-part'), json=unknown).status_code == 422
    assert client.put(_url(other, 'theory-design/draft'), headers=_headers('wrong-task'), json=body).status_code == 409
    assert client.put(draft, headers=_headers('wrong-design'),
                      json={**body, 'design_id': 'another-design'}).status_code == 409
    assert client.put(draft, headers=_headers('blank'), json=_answers(2, first=' \n ')).status_code == 422
    assert client.put(draft, headers=_headers('unable-text'),
                      json=_answers(2, second_state='unable')).status_code == 422
    assert client.get(draft).json()['revision'] == 2
    assert client.get(draft).json()['answers'][1]['state'] == 'unanswered'
    assert database.execute('SELECT submitted_at FROM attempt').fetchone()[0] is None
    assert database.execute('SELECT COUNT(*) FROM review_round').fetchone()[0] == 0


def test_combined_answer_budget_is_enforced_for_draft_and_submit(exercise):
    client, database, task, _, digest = exercise
    assert _start(client, task, digest).status_code == 200
    prefix = '[小问 1·用户回答]\n\n\n[小问 2·用户回答]\n'
    remaining = 30_000 - len(prefix) - 1
    too_long = _answers(first='甲', second='乙' * (remaining + 1))
    assert client.put(_url(task, 'theory-design/draft'), headers=_headers('big-draft'), json=too_long).status_code == 422
    assert client.post(_url(task, 'theory-design/submit'), headers=_headers('big-final'), json=too_long).status_code == 422
    exact = _answers(first='甲', second='乙' * remaining)
    response = client.post(_url(task, 'theory-design/submit'), headers=_headers('exact-length'), json=exact)
    assert response.status_code == 200, response.text
    assert database.execute('SELECT length(answer_text) FROM attempt').fetchone()[0] == 30_000
    assert database.execute('SELECT submission_coverage FROM theory_attempt_state').fetchone()[0] == 'full'


def test_all_unable_uses_old_review_basis_conflict_and_preserves_existing_round(exercise):
    client, database, task, _, digest = exercise
    question = database.execute('SELECT question_id FROM task WHERE id=?', (task,)).fetchone()[0]
    database.execute('INSERT INTO review_basis VALUES (?,?,?,?)',
                     ('another-basis', question, 'independent-version', NOW.isoformat()))
    round_id = enter_review(database, question, 'another-basis', 'review', NOW)
    database.commit()
    assert _start(client, task, digest).status_code == 200
    route = _url(task, 'theory-design/submit')
    body = _answers(first='', second='', second_state='unable')
    body['answers'][0]['state'] = 'unable'
    body['mastery_level'] = 'unknown'
    assert client.post(route, headers=_headers('unknown-basis'), json=body).status_code == 409
    assert client.get(_url(task, 'theory-design/draft')).json()['revision'] == 1
    body.update(review_choice='keep_existing', expected_review_round_id=round_id)
    result = client.post(route, headers=_headers('keep-basis'), json=body)
    assert result.status_code == 200, result.text
    assert result.json()['explicit_unable'] and result.json()['evaluation_status'] == 'not_requested'
    assert database.execute('SELECT answer_text FROM attempt').fetchone()[0] is None
    assert database.execute('SELECT status FROM review_round WHERE id=?', (round_id,)).fetchone()[0] == 'active'
    assert database.execute('SELECT COUNT(*) FROM valid_review_pass').fetchone()[0] == 0


@pytest.mark.parametrize('failing_writer', [
    'app.learning.practice._save_submission_result', 'app.learning.theory_design_submission._save_idempotent',
])
def test_receipt_failure_rolls_back_finalized_answer_and_all_parent_facts(exercise, monkeypatch, failing_writer):
    client, database, task, _, digest = exercise
    assert _start(client, task, digest).status_code == 200
    saved = _answers(first='已保存草稿')
    assert client.put(_url(task, 'theory-design/draft'), headers=_headers('saved-progress'), json=saved).status_code == 200
    final = _answers(2, first='最终文本', note='本次提交')
    route = _url(task, 'theory-design/submit')

    def fail(*args, **kwargs):
        raise RuntimeError('synthetic receipt failure')

    with monkeypatch.context() as failure:
        failure.setattr(failing_writer, fail)
        with pytest.raises(RuntimeError, match='synthetic receipt failure'):
            client.post(route, headers=_headers('retry-final'), json=final)
    row = database.execute('SELECT finalized_at,revision FROM theory_attempt_state').fetchone()
    assert tuple(row) == (None, 2)
    assert database.execute('SELECT submitted_at FROM attempt').fetchone()[0] is None
    assert database.execute('SELECT status FROM task WHERE id=?', (task,)).fetchone()[0] == 'in_progress'
    assert not database.execute("SELECT 1 FROM model_job WHERE purpose='theory_evaluation'").fetchone()
    assert not database.execute('SELECT 1 FROM review_round').fetchone()
    assert client.get(_url(task, 'theory-design/draft')).json()['answers'] == saved['answers']
    result = client.post(route, headers=_headers('retry-final'), json=final)
    assert result.status_code == 200
    assert client.post(route, headers=_headers('retry-final'), json=final).json() == result.json()
    assert database.execute("SELECT COUNT(*) FROM model_job WHERE purpose='theory_evaluation'").fetchone()[0] == 1


def test_abandon_recover_and_source_version_update_preserve_the_frozen_attempt(monkeypatch):
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources', list)
    with TestClient(app) as first, closing(connect_database(app.state.database_path)) as database:
        task, _, digest, drafts = prepared_design(database, day=local_today() - timedelta(days=1))
        assert _start(first, task, digest).status_code == 200
        body = _answers(first='跨天草稿', note='旧备注')
        assert first.put(_url(task, 'theory-design/draft'), headers=_headers('before-restart'), json=body).status_code == 200
        original = database.execute('SELECT question_version_id FROM attempt').fetchone()[0]
        revised = [replace(item, prompt='来源新版' + item.prompt) for item in drafts]
        publish_snapshot(database, 'source-theory', '2', '2', blocks('新版'), revised, 'v1')
        current = database.execute('SELECT q.current_version_id FROM question q JOIN task t ON t.question_id=q.id WHERE t.id=?',
                                   (task,)).fetchone()[0]
        assert current != original
        response = first.post('/api/practice/abandon', headers=_headers('abandon-draft'),
                              json={'tasks': [{'id': task, 'status': 'in_progress'}]})
        assert response.status_code == 200, response.text
        cancelled_at = database.execute('SELECT cancelled_at FROM task WHERE id=?', (task,)).fetchone()[0]
        assert first.get(_url(task, 'theory-design/draft')).status_code == 409
    with TestClient(app) as second, closing(connect_database(app.state.database_path)) as database:
        response = second.post('/api/practice/recover', headers=_headers('recover-draft'),
                               json={'id': task, 'cancelled_at': cancelled_at})
        assert response.status_code == 200 and response.json()['status'] == 'in_progress'
        restored = second.get(_url(task, 'theory-design/draft')).json()
        assert restored['output_hash'] == digest and restored['answers'] == body['answers']
        assert restored['revision'] == 2 and restored['note'] == '旧备注'
        assert second.get(_url(task, 'theory-design')).json()['public']['parts'][0]['question'] == '第一个小问'
        assert tuple(database.execute('SELECT question_version_id,submitted_at FROM attempt').fetchone()) == (original, None)
        assert not database.execute('SELECT 1 FROM review_round').fetchone()
