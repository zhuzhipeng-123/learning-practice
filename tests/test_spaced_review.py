import json
import random
import sqlite3
from datetime import UTC, datetime, timedelta

import pytest

from app.domain import Submission
from app.learning.daily_context import daily_contexts
from app.learning.learning_clock import local_date, local_today
from app.learning.practice import start_attempt, submit_code
from app.learning.review import enter_review, get_active_round
from app.learning.review_schedule import schedule_states
from app.learning.task_allocation import add_tasks, ensure_daily_plan
from app.plugins.today.current_practice import draw_daily_batch
from app.plugins.today.tasks import _select_questions
from tests.learning_fixtures import pool

START = datetime(2026, 1, 1, 12, tzinfo=UTC)


def prepare(database):
    pool(database, 1, 'code')
    question = database.execute('SELECT id FROM question').fetchone()[0]
    basis = database.execute('SELECT review_basis_id FROM question_version').fetchone()[0]
    round_id = enter_review(database, question, basis, 'manual', START)
    database.commit()
    return question, round_id


def answer(database, question, at, result='can_solve'):
    key = 'spaced-' + at.isoformat()
    plan = ensure_daily_plan(database, local_date(at), key)
    task = add_tasks(database, plan['plan_id'], [question], 'review', key + '-task')['created_task_ids'][0]
    start_attempt(database, task, 'web', at)
    submit_code(database, Submission(task, key + '-submit', at, 'web', code_self_result=result))
    return task


def test_graduation_is_spaced_independent_and_becomes_maintenance(database):
    question, round_id = prepare(database)
    for day in (1, 4, 11):
        answer(database, question, START + timedelta(days=day))
    before = database.total_changes
    state = schedule_states(database, now=START + timedelta(days=12))[round_id]
    assert database.total_changes == before
    assert state['phase'] == 'maintenance' and state['streak_count'] == 3
    assert state['last_gap_days'] == 7 and state['next_interval_days'] >= 30
    assert not state['eligible_now']
    assert get_active_round(database, question)['id'] == round_id
    assert database.execute('SELECT COUNT(*) FROM valid_review_pass').fetchone()[0] == 3
    failure = START + timedelta(days=13)
    answer(database, question, failure, 'cannot_solve')
    state = schedule_states(database, now=failure + timedelta(hours=1))[round_id]
    assert state['phase'] == 'consolidating' and state['streak_count'] == 0
    assert database.execute('SELECT COUNT(*) FROM valid_review_pass').fetchone()[0] == 3


@pytest.mark.parametrize('days,expected', [((1, 2, 3), 3), ((1, 1, 1), 1)])
def test_repeated_or_too_close_successes_do_not_graduate(database, days, expected):
    question, round_id = prepare(database)
    for index, day in enumerate(days):
        answer(database, question, START + timedelta(days=day, hours=index))
    state = schedule_states(database, now=START + timedelta(days=5))[round_id]
    assert state['phase'] == 'consolidating' and state['streak_count'] == expected


def test_first_learning_enters_review_without_rebinding_or_credit(database):
    pool(database, 1, 'code')
    batch = draw_daily_batch(database, local_today(), 1, 0, {}, 'first-learning', '', old_percent=0)
    task = batch['task_ids'][0]
    now = datetime.now(UTC)
    attempt = start_attempt(database, task, 'web', now)
    submission = Submission(task, 'first-learning-submit', now, 'web', code_self_result='can_solve')
    result = submit_code(database, submission)
    question = database.execute('SELECT question_id FROM task WHERE id=?', (task,)).fetchone()[0]
    active = get_active_round(database, question)
    assert active is not None
    assert database.execute('SELECT review_round_id FROM attempt WHERE id=?', (attempt,)).fetchone()[0] is None
    assert database.execute('SELECT COUNT(*) FROM valid_review_pass').fetchone()[0] == 0
    assert schedule_states(database, now=now)[active['id']]['streak_count'] == 0
    assert submit_code(database, submission) == result
    assert database.execute('SELECT COUNT(*) FROM review_round').fetchone()[0] == 1
    assert draw_daily_batch(database, local_today(), 1, 0, {}, 'first-learning', '', old_percent=0) == batch
    assert daily_contexts(database, [database.execute('SELECT * FROM task WHERE id=?', (task,)).fetchone()])[task]['kind'] == 'new'


def test_daily_draw_excludes_practiced_unenrolled_and_not_yet_due(database):
    pool(database, 3, 'code')
    rows = database.execute('SELECT q.id,v.review_basis_id FROM question q JOIN question_version v ON v.id=q.current_version_id ORDER BY q.rowid').fetchall()
    database.execute('UPDATE question SET first_submitted_at=? WHERE id=?', (START.isoformat(), rows[0]['id']))
    now = datetime.now(UTC)
    future = enter_review(database, rows[1]['id'], rows[1]['review_basis_id'], 'initial_practice', now)
    database.commit()
    selected, _ = _select_questions(database, 3, 0, {}, random.Random(1), old_percent=100)
    assert [row['id'] for row in selected] == [rows[2]['id']]
    assert not schedule_states(database, now=now)[future]['eligible_now']
    old = enter_review(database, rows[0]['id'], rows[0]['review_basis_id'], 'manual', now - timedelta(days=3))
    database.commit()
    batch = draw_daily_batch(database, local_today(), 1, 0, {}, 'due-only', '', old_percent=100)
    task = database.execute('SELECT * FROM task WHERE id=?', (batch['task_ids'][0],)).fetchone()
    context = batch['daily_contexts'][task['id']]
    assert task['question_id'] == rows[0]['id']
    assert context['selection_policy'] == 'due-review-v2' and context['review_round_id'] == old
    assert context['kind'] == 'old'
    assert batch['old_percent'] == 100


def test_frozen_policy_is_owned_immutable_and_deterministic(database):
    question, round_id = prepare(database)
    answer(database, question, START + timedelta(days=1))
    snapshot = database.execute('SELECT * FROM review_schedule_policy WHERE review_round_id=?', (round_id,)).fetchone()
    settings = json.loads(snapshot['scheduler_json'])
    assert settings['desired_retention'] == 0.9 and not settings['enable_fuzzing']
    assert settings['maximum_interval'] == 90
    first = schedule_states(database, now=START + timedelta(days=2))
    assert schedule_states(database, now=START + timedelta(days=2)) == first
    with pytest.raises(sqlite3.IntegrityError, match='frozen'):
        database.execute("UPDATE review_schedule_policy SET activated_at='changed'")
    database.rollback()


def test_same_day_success_does_not_inflate_fsrs_interval(database):
    question, round_id = prepare(database)
    answer(database, question, START + timedelta(days=1))
    first = schedule_states(database, now=START + timedelta(days=2))[round_id]
    answer(database, question, START + timedelta(days=1, hours=1))
    second = schedule_states(database, now=START + timedelta(days=2))[round_id]
    assert second['card'] == first['card']
    assert second['streak_count'] == 1


@pytest.mark.parametrize('channel', ['question', 'attempt', 'history'])
def test_every_exposure_channel_blocks_credit_and_resets_learning_gap(database, channel):
    question, round_id = prepare(database)
    for day in (1, 4):
        answer(database, question, START + timedelta(days=day))
    hint = START + timedelta(days=10, hours=23)
    if channel == 'question':
        database.execute('INSERT INTO question_exposure VALUES (?,?)', (question, hint.isoformat()))
    else:
        old = database.execute('SELECT id FROM attempt ORDER BY rowid LIMIT 1').fetchone()[0]
        if channel == 'attempt':
            database.execute('UPDATE attempt SET answer_exposed_at=? WHERE id=?', (hint.isoformat(), old))
        else:
            database.execute('INSERT INTO answer_exposure VALUES (?,?)', (old, hint.isoformat()))
    answer(database, question, START + timedelta(days=11))
    state = schedule_states(database, now=START + timedelta(days=11, minutes=1))[round_id]
    assert state['phase'] == 'consolidating' and state['streak_count'] == 2
    assert state['blocker'] == 'exposure'
    # A later independent success still has a short gap since the hinted submission.
    answer(database, question, START + timedelta(days=13))
    state = schedule_states(database, now=START + timedelta(days=14))[round_id]
    assert state['streak_count'] == 3 and state['last_gap_days'] == 2
    assert state['phase'] == 'consolidating'


def test_late_theory_correction_replays_submission_order_and_revokes_graduation(database):
    from app.learning.practice import adopt_theory_evaluation
    from tests.learning_fixtures import attempt, context
    pool(database, 1, 'theory')
    question = database.execute('SELECT id FROM question').fetchone()[0]
    round_id = enter_review(database, question, context(database, question)['review_basis_id'], 'manual', START)
    ids = []
    for day in (1, 4, 11):
        at = START + timedelta(days=day)
        current = attempt(database, question, at, round_id=round_id)
        adopt_theory_evaluation(database, current, 'aligned', at, corrected_by_user=True)
        ids.append(current)
    state = schedule_states(database, now=START + timedelta(days=12))[round_id]
    assert state['phase'] == 'maintenance'
    adopt_theory_evaluation(database, ids[1], 'needs_review', START + timedelta(days=13), corrected_by_user=True)
    state = schedule_states(database, now=START + timedelta(days=14))[round_id]
    assert state['phase'] == 'consolidating' and state['streak_count'] == 1
    assert state['latest_result'] == 'success'
    assert database.execute('SELECT COUNT(*) FROM evaluation').fetchone()[0] == 4
    assert database.execute('SELECT COUNT(*) FROM valid_review_pass').fetchone()[0] == 2


@pytest.mark.parametrize('outcome', ['pending', 'unable_to_assess'])
def test_unresolved_theory_is_not_failure_or_success_and_blocks_draw(database, outcome):
    from tests.learning_fixtures import attempt, context, evaluate
    pool(database, 1, 'theory')
    question = database.execute('SELECT id FROM question').fetchone()[0]
    round_id = enter_review(database, question, context(database, question)['review_basis_id'], 'manual', START)
    current = attempt(database, question, START + timedelta(days=1), round_id=round_id)
    if outcome != 'pending':
        evaluate(database, current, outcome, at=START + timedelta(days=1), human=True)
    state = schedule_states(database, now=START + timedelta(days=4))[round_id]
    assert state['streak_count'] == 0 and state['card']['last_review'] is None
    assert state['blocker'] == ('pending' if outcome == 'pending' else 'reference')
    assert not state['eligible_now']
    selected, _ = _select_questions(database, 0, 1, {}, random.Random(1), old_percent=100)
    assert not selected


def test_started_before_policy_activation_cannot_supply_new_credit(database):
    from app.learning.review_schedule import create_policy
    from tests.learning_fixtures import attempt, review
    pool(database, 1, 'code')
    question = database.execute('SELECT id FROM question').fetchone()[0]
    round_id = review(database, question, START - timedelta(days=3))
    old = attempt(database, question, START - timedelta(days=1), round_id=round_id, code='can_solve')
    create_policy(database, round_id, START)
    database.execute('UPDATE attempt SET submitted_at=?,activity_date=? WHERE id=?',
                     ((START+timedelta(days=1)).isoformat(), local_date(START+timedelta(days=1)).isoformat(), old))
    state = schedule_states(database, now=START+timedelta(days=2))[round_id]
    assert state['streak_count'] == 0 and state['card']['last_review'] is None


def test_initial_theory_admission_returns_true_once_without_retroactive_binding(database):
    from app.learning.practice import submit_theory
    pool(database, 1, 'theory')
    batch = draw_daily_batch(database, local_today(), 0, 1, {}, 'first-theory', '')
    task = batch['task_ids'][0]
    at = datetime.now(UTC)
    start_attempt(database, task, 'web', at)
    submission = Submission(task, 'first-theory-submit', at, 'web', answer_text='An actual answer')
    result = submit_theory(database, submission)
    assert result['review_membership_changed'] is True
    assert submit_theory(database, submission) == result
    assert database.execute('SELECT review_round_id FROM attempt').fetchone()[0] is None
    assert database.execute('SELECT COUNT(*) FROM review_round').fetchone()[0] == 1
    assert database.execute('SELECT COUNT(*) FROM valid_review_pass').fetchone()[0] == 0


def test_new_basis_is_not_drawn_as_the_frozen_old_review_and_pending_is_excluded(database):
    from tests.learning_fixtures import new_version
    question, round_id = prepare(database)
    new_version(database, question)
    selected, _ = _select_questions(database, 1, 0, {}, random.Random(1), old_percent=100)
    assert not selected
    assert schedule_states(database, now=START + timedelta(days=3))[round_id]['eligible_now']
    from tests.learning_fixtures import publish_paths
    fresh = publish_paths(database, ['Pending'], source_id='pending-source', kind='code')[0]['id']
    plan = ensure_daily_plan(database, local_today(), 'pending-plan')
    add_tasks(database, plan['plan_id'], [fresh], 'free_practice', 'pending-task')
    selected, _ = _select_questions(database, 1, 0, {}, random.Random(1), old_percent=0)
    assert not selected


def test_new_free_original_pool_excludes_unsubmitted_active_review(database):
    from app.plugins.free_practice.free_practice import find_new_originals
    question, _ = prepare(database)
    assert not find_new_originals(database, '', True, 'code')
    assert [row['id'] for row in find_new_originals(database, '', False, 'code')] == [question]


@pytest.mark.parametrize('size', [20, 120])
def test_fsrs_suggestions_have_fixed_query_count(database, size):
    from app.plugins.review.suggestions import review_suggestions
    from tests.learning_fixtures import context, publish_paths
    questions = publish_paths(database, ['Batch > '+str(i) for i in range(size)], kind='code')
    for item in questions:
        enter_review(database, item['id'], context(database, item['id'])['review_basis_id'], 'manual', START)
    database.commit()
    statements = []
    database.set_trace_callback(lambda sql: statements.append(sql) if sql.lstrip().upper().startswith('SELECT') else None)
    try:
        rows = review_suggestions(database, now=START + timedelta(days=3))
    finally:
        database.set_trace_callback(None)
    assert len(rows) == size and len(statements) == 13


@pytest.mark.parametrize('fail', [False, True])
def test_v30_upgrade_preserves_all_history_and_full_backup(tmp_path, monkeypatch, fail):
    from app.core.exports import export_learning_data
    from app.storage import migrations
    from app.storage.database import connect_database, initialize_database
    from scripts.restore_backup import restore_backup
    from tests.learning_fixtures import attempt, review
    path = tmp_path/'v30.db'
    database = connect_database(path)
    try:
        with monkeypatch.context() as old:
            old.setattr(migrations, 'CURRENT_VERSION', 30)
            initialize_database(database)
        pool(database, 2, 'code')
        questions = [row[0] for row in database.execute('SELECT id FROM question ORDER BY rowid')]
        active = review(database, questions[0], START)
        ended = review(database, questions[1], START, status='ended', reason='criteria_met')
        saved = attempt(database, questions[0], START+timedelta(days=1), round_id=active, code='can_solve')
        database.execute('INSERT INTO valid_review_pass VALUES (?,?,?,?,?)',
                         ('historical-pass', active, saved, '2026-01-02', (START+timedelta(days=1)).isoformat()))
        database.commit()
        tables = [row[0] for row in database.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
        before = {name:[tuple(row) for row in database.execute(f'SELECT rowid,* FROM "{name}" ORDER BY rowid')] for name in tables}
        assert len(before) == 65
        if fail:
            with monkeypatch.context() as broken:
                broken.setattr(migrations, 'MIGRATION_31', [*migrations.MIGRATION_31, 'SELECT nonexistent_column'])
                with pytest.raises(sqlite3.OperationalError):
                    migrations.migrate(database, backup=False)
            assert database.execute('SELECT MAX(version) FROM schema_version').fetchone()[0] == 30
            assert not database.execute("SELECT 1 FROM sqlite_master WHERE name='review_schedule_policy'").fetchone()
            for name, rows in before.items():
                assert [tuple(row) for row in database.execute(f'SELECT rowid,* FROM "{name}" ORDER BY rowid')] == rows
        migrations.migrate(database, backup=False)
        for name, rows in before.items():
            after = [tuple(row) for row in database.execute(f'SELECT rowid,* FROM "{name}" ORDER BY rowid')]
            if name == 'schema_version':
                assert after[:len(rows)] == rows
                assert [row[1] for row in after[len(rows):]] == [31, 32, 33]
            elif name == 'plugin_registry':
                changed_owners = {'learning', 'assessment'}
                assert [row for row in after if row[1] not in changed_owners] == [
                    row for row in rows if row[1] not in changed_owners
                ]
            else:
                assert after == rows, name
        assert database.execute('SELECT review_round_id FROM review_schedule_policy').fetchall()[0][0] == active
        assert not database.execute('SELECT 1 FROM review_schedule_policy WHERE review_round_id=?', (ended,)).fetchone()
        state = schedule_states(database)[active]
        assert state['streak_count'] == 0 and state['card']['last_review'] is None
        assert state['eligible_now']
        assert database.execute('SELECT COUNT(*) FROM valid_review_pass').fetchone()[0] == 1
        assert not database.execute('PRAGMA foreign_key_check').fetchall()
        archive = export_learning_data(database, tmp_path/'v31.zip', tmp_path/'media')
        tables.extend(['review_schedule_policy', 'daily_checkin', 'checkin_reminder',
                       'theory_task_design', 'theory_attempt_state'])
        frozen = {name:[tuple(row) for row in database.execute(f'SELECT rowid,* FROM "{name}" ORDER BY rowid')] for name in tables}
    finally:
        database.close()
    restore_backup(archive, tmp_path/'restored')
    with sqlite3.connect(tmp_path/'restored/learning.db') as restored:
        assert len(frozen) == 70
        assert {name:[tuple(row) for row in restored.execute(f'SELECT rowid,* FROM "{name}" ORDER BY rowid')] for name in tables} == frozen


def test_policy_remains_readable_and_backed_up_with_review_code_removed(database, tmp_path):
    import os
    import shutil
    import subprocess
    import sys
    from pathlib import Path
    question, round_id = prepare(database)
    answer(database, question, START+timedelta(days=1))
    database.commit()
    root = Path(__file__).resolve().parents[1]
    source = tmp_path/'without-review'
    shutil.copytree(root/'app', source/'app', ignore=shutil.ignore_patterns('__pycache__', 'review'))
    # Only removable plugin code is absent; the resident module app.learning.review remains present.
    assert (source/'app/learning/review.py').is_file()
    shutil.copytree(root/'scripts', source/'scripts', ignore=shutil.ignore_patterns('__pycache__'))
    path = database.execute('PRAGMA database_list').fetchone()[2]
    code = """
import json, socket
from pathlib import Path
import app
assert Path(app.__file__).resolve().is_relative_to(Path.cwd())
def blocked(*args, **kwargs):
    raise AssertionError('External access forbidden')
socket.socket.connect = blocked
from app.storage.database import connect_database
from app.learning.review_schedule import schedule_states
from app.core.exports import export_learning_data
from scripts.restore_backup import restore_backup
with connect_database(DB) as connection:
    before = schedule_states(connection)
    assert ROUND in before
    archive = export_learning_data(connection, Path('backup.zip'), Path('media'))
restore_backup(archive, Path('restored'))
with connect_database(Path('restored/learning.db')) as connection:
    assert schedule_states(connection) == before
print('resident policy and full backup survive absent review plugin')
""".replace('DB', repr(path)).replace('ROUND', repr(round_id))
    result = subprocess.run([sys.executable, '-c', code], cwd=source,
        env={**os.environ, 'PYTHONPATH':str(source), 'AGNES_API_KEY':''}, capture_output=True, text=True, timeout=30, check=False)
    assert result.returncode == 0, result.stdout+result.stderr
