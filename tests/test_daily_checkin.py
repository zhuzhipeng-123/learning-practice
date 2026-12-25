from contextlib import closing
from datetime import date, datetime

import pytest
from fastapi.testclient import TestClient

from app.core.exports import export_learning_data
from app.core.idempotency import IdempotencyConflictError, _save_idempotent
from app.learning.checkin import FIELDS, read_checkin, reminder_day, save_checkin
from app.main import app
from app.storage.database import connect_database
from scripts.restore_backup import restore_backup

DAY = date(2026, 11, 2)
SCORES = dict(zip(FIELDS, [0, 10, 6], strict=True))


def test_checkin_revisions_cas_receipts_and_no_learning_writes(database):
    first = save_checkin(database, DAY, SCORES, '原备注 😀', 0, 'checkin-first')
    assert read_checkin(database, DAY)['exercise'] == 0
    second = save_checkin(database, DAY, {**SCORES, 'study': 9}, '新备注', 1, 'checkin-second')
    assert second['revision'] == 2
    assert save_checkin(database, DAY, SCORES, '原备注 😀', 0, 'checkin-first') == first
    with pytest.raises(IdempotencyConflictError):
        save_checkin(database, DAY, SCORES, '旧窗口', 1, 'checkin-stale')
    assert database.execute('SELECT COUNT(*) FROM daily_checkin').fetchone()[0] == 2
    for table in ('attempt', 'task', 'reflection', 'mastery_assessment', 'model_job'):
        assert database.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0] == 0


@pytest.mark.parametrize('value', [-1, 11, 1.5, True, '5', None])
def test_checkin_rejects_invalid_scores_without_partial_save(database, value):
    with pytest.raises(ValueError):
        save_checkin(database, DAY, {**SCORES, 'study': value}, '', 0, 'invalid')
    assert read_checkin(database, DAY) is None


def test_checkin_backup_retains_all_revisions_and_rowids(database, tmp_path):
    save_checkin(database, DAY, {**SCORES, 'enjoyment': 8}, '备注', 0, 'backup-rating')
    save_checkin(database, DAY, SCORES, '新版', 1, 'backup-rating-new')
    tables = [r[0] for r in database.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
    before = {t: [tuple(row) for row in database.execute(f'SELECT rowid,* FROM "{t}" ORDER BY rowid')] for t in tables}
    archive = export_learning_data(database, tmp_path/'all.zip', tmp_path/'media')
    restore_backup(archive, tmp_path/'restored')
    with closing(connect_database(tmp_path/'restored/learning.db')) as restored:
        assert len(before) == 70
        assert before == {t: [tuple(row) for row in restored.execute(f'SELECT rowid,* FROM "{t}" ORDER BY rowid')] for t in tables}
        assert read_checkin(restored, DAY)['revision'] == 2
        assert read_checkin(restored, DAY)['enjoyment'] == 8


def test_checkin_api_disk_reopen_and_validation(monkeypatch):
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources', list)
    headers = {'X-Requested-With': 'learning-practice', 'Idempotency-Key': 'api-rating'}
    body = {**SCORES, 'note': '<script>literal</script> 😀', 'expected_revision': 0}
    with TestClient(app) as client:
        path = app.state.database_path
        assert client.put('/api/checkins/2026-11-02', headers=headers, json=body).status_code == 200
        assert client.put('/api/checkins/2026-11-02', headers=headers, json=body).status_code == 200
        assert client.put('/api/checkins/2026-11-02', headers=headers, json={**body, 'life': True}).status_code == 422
        assert client.get('/daily-checkin?day=2026-11-02').status_code == 200
    with closing(connect_database(path)) as db:
        assert read_checkin(db, DAY)['note'] == body['note']
    with TestClient(app) as client:
        page = client.get('/daily-checkin?day=2026-11-02')
        assert '&lt;script&gt;literal&lt;/script&gt;' in page.text
        assert page.text.count(' data-score ') == 3
        assert '享受' not in page.text and 'score-enjoyment' not in page.text
        schema = client.get('/openapi.json').json()['components']['schemas']['CheckinRequest']
        assert set(schema['properties']) == {*FIELDS, 'note', 'expected_revision'}


def test_original_four_score_request_recovers_frozen_receipt_without_new_revision(monkeypatch):
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources', list)
    headers = {'X-Requested-With': 'learning-practice', 'Idempotency-Key': 'legacy-rating'}
    legacy = {**SCORES, 'enjoyment': 8}
    stamp = '2026-11-02T15:00:00Z'
    receipt = {'id': 'old', 'activity_date': DAY.isoformat(), 'revision': 1, 'saved_at': stamp}
    with TestClient(app) as client:
        with closing(connect_database(app.state.database_path)) as db:
            db.execute('INSERT INTO daily_checkin VALUES (?,?,?,?,?,?,?,?,?)',
                       ('old', DAY.isoformat(), 0, 10, 6, 8, '旧备注', 1, stamp))
            _save_idempotent(db, 'legacy-rating', 'daily_checkin',
                             {'day': DAY.isoformat(), 'scores': legacy,
                              'note': '旧备注', 'expected_revision': 0}, receipt, stamp)
            db.commit()
        response = client.put(f'/api/checkins/{DAY}', headers=headers,
                              json={**legacy, 'note': '旧备注', 'expected_revision': 0})
        assert response.status_code == 200 and response.json() == receipt
        response = client.put(f'/api/checkins/{DAY}', headers={**headers, 'Idempotency-Key': 'new-rating'},
                              json={**SCORES, 'note': '新备注', 'expected_revision': 1})
        assert response.status_code == 200 and response.json()['revision'] == 2
        with closing(connect_database(app.state.database_path)) as db:
            assert [tuple(row) for row in db.execute(
                'SELECT revision, enjoyment, note FROM daily_checkin ORDER BY revision'
            )] == [(1, 8, '旧备注'), (2, 8, '新备注')]


@pytest.mark.parametrize(('stamp','expected'), [('2026-11-02T23:30:00','2026-11-02'),
                                               ('2026-11-03T00:10:00','2026-11-02'),
                                               ('2026-11-03T09:00:00','2026-11-02')])
def test_delayed_reminder_binds_previous_evening(stamp, expected):
    assert reminder_day(datetime.fromisoformat(stamp), '23:30').isoformat() == expected


@pytest.mark.parametrize('fail', [False, True])
def test_v31_checkin_upgrade_is_atomic_and_preserves_history(tmp_path, monkeypatch, fail):
    import sqlite3

    from app.storage import migrations
    from app.storage.database import initialize_database
    with closing(connect_database(tmp_path/'previous.db')) as db:
        with monkeypatch.context() as old:
            old.setattr(migrations, 'CURRENT_VERSION', 31)
            initialize_database(db)
        db.execute("INSERT INTO question(id,question_type,source_kind,created_at) VALUES ('retained','code','feishu','2026-11-02')")
        db.commit()
        tables = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
        before = {t: [tuple(r) for r in db.execute(f'SELECT rowid,* FROM "{t}" ORDER BY rowid')] for t in tables}
        assert len(before) == 66
        if fail:
            with monkeypatch.context() as broken:
                broken.setattr(migrations, 'MIGRATION_32', [*migrations.MIGRATION_32, 'SELECT missing_column'])
                with pytest.raises(sqlite3.OperationalError):
                    migrations.migrate(db, backup=False)
            assert not db.execute("SELECT 1 FROM sqlite_master WHERE name='daily_checkin'").fetchone()
            assert before == {t: [tuple(r) for r in db.execute(f'SELECT rowid,* FROM "{t}" ORDER BY rowid')] for t in tables}
        migrations.migrate(db, backup=False)
        for table, rows in before.items():
            after = [tuple(r) for r in db.execute(f'SELECT rowid,* FROM "{table}" ORDER BY rowid')]
            if table == 'schema_version':
                assert after[:len(rows)] == rows and [row[1] for row in after[len(rows):]] == [32, 33]
            elif table != 'plugin_registry':
                assert after == rows
        save_checkin(db, DAY, SCORES, 'new independent record', 0, 'post-upgrade')
        assert db.execute('SELECT id FROM question').fetchone()[0] == 'retained'


def test_reminder_time_default_edit_and_stale_receipt(database):
    from app.learning.checkin import read_reminder, save_reminder
    assert read_reminder(database) == {'time': '23:00', 'revision': 0}
    first = save_reminder(database, '22:15', 0, 'reminder-first')
    save_reminder(database, '21:40', 1, 'reminder-second')
    assert save_reminder(database, '22:15', 0, 'reminder-first') == first
    assert read_reminder(database)['time'] == '21:40'
    with pytest.raises(IdempotencyConflictError):
        save_reminder(database, '23:00', 0, 'reminder-stale')
    assert reminder_day(datetime.fromisoformat('2026-11-02T22:00:00'), '21:40') == DAY


def test_reminder_api_os_failure_is_explicit_and_retry_applies_latest(monkeypatch):
    from app.learning.checkin import read_reminder
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources', list)
    applied = []
    def apply(db):
        applied.append(read_reminder(db)['time'])
        return {**read_reminder(db), 'scheduled': False}
    monkeypatch.setattr('app.routes.checkin.apply_reminder', apply)
    headers = {'X-Requested-With': 'learning-practice', 'Idempotency-Key': 'reminder-api'}
    with TestClient(app) as client:
        body = {'time': '23:00', 'expected_revision': 0}
        response = client.put('/api/checkin-reminder', headers=headers, json=body)
        assert response.status_code == 200 and response.json()['scheduled'] is False
        assert client.put('/api/checkin-reminder', headers=headers, json=body).json() == response.json()
        assert applied == ['23:00', '23:00']
        assert client.put('/api/checkin-reminder', headers=headers, json={**body, 'time': '25:00'}).status_code == 422


def test_reminder_toggle_confirms_windows_state_and_preserves_saved_time(monkeypatch):
    import json
    from types import SimpleNamespace

    from app.routes import checkin

    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources', list)
    monkeypatch.setattr(checkin, 'os', SimpleNamespace(name='nt'))
    state = 'enabled'
    time = '23:00'
    mutations = []

    def run_reminder(action, *args, **kwargs):
        nonlocal state, time
        if action == 'Inspect':
            return SimpleNamespace(stdout=json.dumps({'state': state, 'time': time}).encode())
        mutations.append(action)
        time = args[1]
        if action != 'Install':
            state = 'enabled' if action == 'Enable' else 'disabled'
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(checkin, 'run_reminder', run_reminder)
    path = '/api/checkin-reminder/status'
    headers = {'X-Requested-With': 'learning-practice', 'Idempotency-Key': 'new-time'}
    with TestClient(app) as client:
        assert 'reminder-toggle' in client.get('/daily-checkin').text
        assert client.put(path, json={'enabled': False}).status_code == 403
        assert client.put(path, headers=headers, json={'enabled': 'false'}).status_code == 422
        for _ in range(2):
            response = client.put(path, headers=headers, json={'enabled': False})
            assert response.status_code == 200
            assert response.json()['state'] == 'disabled'
        body = {'time': '21:45', 'expected_revision': 0}
        assert client.put('/api/checkin-reminder', headers=headers, json=body).json()['scheduled']
        assert client.get(path).json()['state'] == 'disabled'
        response = client.put(path, headers=headers, json={'enabled': True})
        assert response.json() == {'state': 'enabled', 'time': '21:45'}
        assert mutations == ['Disable', 'Install', 'Enable']
        state = 'mismatch'
        assert client.put(path, headers=headers, json={'enabled': False}).status_code == 409
        assert mutations == ['Disable', 'Install', 'Enable']
