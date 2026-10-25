import sqlite3
from contextlib import closing
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.core.exports import export_learning_data
from app.domain import Submission
from app.learning.dashboard import day_details, heatmap
from app.learning.history import question_history
from app.learning.practice import (
    PracticeError,
    add_question_to_review,
    expose_answer,
    set_mastery_level,
    start_attempt,
    submit_code,
    submit_theory,
    submit_unable,
)
from app.main import app
from app.plugins.reflection.context import reflection_context
from app.plugins.review.suggestions import review_suggestions
from app.storage import migrations
from app.storage.database import connect_database, initialize_database
from scripts.restore_backup import restore_backup
from tests.learning_fixtures import mastery, publish_paths, review
from tests.test_practice_review import make_plan, seed_question

NOW = datetime(2026, 9, 11, 8, tzinfo=UTC)


@pytest.mark.parametrize('kind', ['code', 'theory'])
@pytest.mark.parametrize('level', ['unknown', 'partial', 'proficient'])
def test_normal_answer_saves_level_without_becoming_explicit_unable(database, monkeypatch, kind, level):
    monkeypatch.setattr('app.learning.practice.local_today', lambda: NOW.date())
    question = seed_question(database, kind)
    task = make_plan(database, kind)
    start_attempt(database, task['id'], 'daily', NOW)
    submission = Submission(task['id'], 'normal-level', NOW, 'daily', answer_text='My answer',
                            note='My personal note', mastery_level=level,
                            code_self_result='can_solve' if kind == 'code' else None)
    operation = submit_code if kind == 'code' else submit_theory
    result = operation(database, submission)
    assert operation(database, submission) == result
    stored = database.execute('SELECT * FROM mastery_assessment').fetchone()
    assert stored['level'] == level and stored['attempt_id'] == result['attempt_id']
    assert database.execute('SELECT COUNT(*) FROM review_round').fetchone()[0] == 0
    assert database.execute('SELECT COUNT(*) FROM valid_review_pass').fetchone()[0] == 0
    assert not question_history(database, question)['attempts'][0]['explicit_unable']
    details = day_details(database, NOW.date())
    assert not details['groups']['cannot']
    assert len(details['groups']['can' if kind == 'code' else 'pending']) == 1
    reflected = reflection_context(database, NOW.date())
    assert not reflected['wrong_answers']
    assert '明确不会' not in reflected['records'][0]['assessment_status']


@pytest.mark.parametrize('kind', ['code', 'theory'])
def test_proficient_cannot_be_submitted_as_explicit_unable(database, monkeypatch, kind):
    monkeypatch.setattr('app.learning.practice.local_today', lambda: NOW.date())
    seed_question(database, kind)
    task = make_plan(database, kind)
    start_attempt(database, task['id'], 'daily', NOW)
    submission = Submission(task['id'], 'contradictory-level', NOW, 'daily', mastery_level='proficient',
                            code_self_result='cannot_solve' if kind == 'code' else None)
    with pytest.raises(PracticeError, match='熟练'):
        (submit_code if kind == 'code' else submit_unable)(database, submission)
    assert database.execute('SELECT submitted_at FROM attempt').fetchone()[0] is None
    assert database.execute('SELECT COUNT(*) FROM mastery_assessment').fetchone()[0] == 0
    assert database.execute('SELECT COUNT(*) FROM review_round').fetchone()[0] == 0


def test_legacy_receipt_cannot_overwrite_new_proficient_choice(database, monkeypatch):
    monkeypatch.setattr('app.learning.practice.local_today', lambda: NOW.date())
    seed_question(database, 'theory')
    task = make_plan(database, 'theory')
    start_attempt(database, task['id'], 'daily', NOW)
    original = Submission(task['id'], 'legacy-vague', NOW, 'daily', mastery_level='vague')
    first = submit_unable(database, original)
    before = (heatmap(database, NOW.date())['activities'],
              database.execute('SELECT COUNT(*) FROM valid_review_pass').fetchone()[0])
    updated = set_mastery_level(database, task['id'], 'proficient', 'new-proficient', first['mastery_id'])
    assert set_mastery_level(database, task['id'], 'proficient', 'new-proficient', first['mastery_id']) == updated
    assert submit_unable(database, original) == first
    assert database.execute('SELECT level FROM mastery_assessment ORDER BY rowid DESC').fetchone()[0] == 'proficient'
    assert (heatmap(database, NOW.date())['activities'],
            database.execute('SELECT COUNT(*) FROM valid_review_pass').fetchone()[0]) == before


@pytest.mark.parametrize('fail', [False, True])
def test_v29_upgrade_preserves_old_levels_rowids_and_backup(tmp_path, monkeypatch, fail):
    path = tmp_path / 'legacy.db'
    with closing(connect_database(path)) as database:
        with monkeypatch.context() as old:
            old.setattr(migrations, 'CURRENT_VERSION', 29)
            initialize_database(database)
        question = seed_question(database, 'theory')
        basis = database.execute('SELECT review_basis_id FROM question_version').fetchone()[0]
        for index, level in enumerate(('unknown', 'vague', 'partial'), start=1):
            database.execute('INSERT INTO mastery_assessment(rowid,id,question_id,review_basis_id,level,request_key,created_at) VALUES (?,?,?,?,?,?,?)',
                             (index*10, 'old-'+level, question, basis, level, 'key-'+level, NOW.isoformat()))
        database.commit()
        before = [tuple(r) for r in database.execute('SELECT rowid,* FROM mastery_assessment ORDER BY rowid')]
        if fail:
            monkeypatch.setattr(migrations, 'MIGRATION_30', [*migrations.MIGRATION_30, 'SELECT nonexistent_column'])
            with pytest.raises(sqlite3.OperationalError):
                migrations.migrate(database, backup=False)
            assert database.execute('SELECT MAX(version) FROM schema_version').fetchone()[0] == 29
        else:
            migrations.migrate(database, backup=False)
            assert database.execute('SELECT MAX(version) FROM schema_version').fetchone()[0] == 30
        assert [tuple(r) for r in database.execute('SELECT rowid,* FROM mastery_assessment ORDER BY rowid')] == before
        assert {r[1] for r in database.execute('PRAGMA index_list(mastery_assessment)')} >= {'mastery_assessment_current','mastery_assessment_attempt'}
        assert not database.execute('PRAGMA foreign_key_check').fetchall()
        if fail:
            return
        database.execute('INSERT INTO mastery_assessment VALUES (?,?,?,?,?,?,?)',
                         ('new-proficient', question, basis, None, 'proficient', 'new-key', NOW.isoformat()))
        database.commit()
        after = [tuple(r) for r in database.execute('SELECT rowid,* FROM mastery_assessment ORDER BY rowid')]
        archive = export_learning_data(database, tmp_path / 'mastery.zip', tmp_path / 'media')
    restore_backup(archive, tmp_path / 'restored')
    with closing(connect_database(tmp_path / 'restored/learning.db')) as restored:
        assert [tuple(r) for r in restored.execute('SELECT rowid,* FROM mastery_assessment ORDER BY rowid')] == after


@pytest.mark.parametrize('kind', ['code', 'theory'])
def test_http_answer_accepts_proficiency_and_exposes_three_choices(monkeypatch, kind):
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources', list)
    monkeypatch.setattr('app.learning.practice.local_today', lambda: date(2026, 9, 11))
    monkeypatch.setattr('app.learning.lifecycle.local_today', lambda: date(2026, 9, 11))
    with TestClient(app) as client, closing(connect_database(app.state.database_path)) as database:
        seed_question(database, kind)
        task = make_plan(database, kind)
        start_attempt(database, task['id'], 'web', NOW)
        body = {'submitted_at':NOW.isoformat(), 'entry_mode':'web', 'answer_text':'Independent answer',
                'note':'Separate note', 'mastery_level':'proficient'}
        if kind == 'code':
            body['code_self_result'] = 'can_solve'
        response = client.post(f'/api/tasks/{task["id"]}/{kind}-submit', json=body,
                               headers={'Idempotency-Key':'http-proficient','X-Requested-With':'learning-practice'})
        assert response.status_code == 200, response.text
        assert database.execute('SELECT level FROM mastery_assessment').fetchone()[0] == 'proficient'
        html = client.get('/practice/' + task['id']).text
        assert '明确不会，已加入复习' not in html
        assert '<option value="proficient" selected>熟练</option>' in html


def test_nonindependent_code_success_with_level_is_not_a_failure(database, monkeypatch):
    monkeypatch.setattr('app.learning.practice.local_today', lambda: NOW.date())
    question = seed_question(database, 'code')
    add_question_to_review(database, question, 'explicit_click', NOW)
    task = make_plan(database, 'code')
    start_attempt(database, task['id'], 'daily', NOW)
    expose_answer(database, task['id'], NOW)
    submit_code(database, Submission(task['id'], 'nonindependent-level', NOW, 'daily',
                                    code_self_result='can_solve', mastery_level='proficient'))
    suggestion = review_suggestions(database, now=NOW+timedelta(hours=1))[0]
    assert not suggestion['needs_reinforcement']
    assert database.execute('SELECT COUNT(*) FROM valid_review_pass').fetchone()[0] == 0


def test_review_filter_groups_legacy_vague_with_partial(monkeypatch):
    with TestClient(app) as client, closing(connect_database(app.state.database_path)) as database:
        questions = publish_paths(database, ['Topic > '+name for name in ('Old vague','Old partial','Proficient')])
        for question, level in zip(questions, ('vague','partial','proficient')):
            review(database, question['id']);mastery(database, question['id'], level=level)
        database.commit()
        html = client.get('/review?mastery=partial').text
        assert all(f'data-review-question="{q["id"]}"' in html for q in questions[:2])
        assert f'data-review-question="{questions[2]["id"]}"' not in html
        proficient = client.get('/review?mastery=proficient').text
        assert f'data-review-question="{questions[2]["id"]}"' in proficient
        assert '<option value="vague"' not in proficient
        assert [r[0] for r in database.execute('SELECT level FROM mastery_assessment ORDER BY rowid')] == ['vague','partial','proficient']
