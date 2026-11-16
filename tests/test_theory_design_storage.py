import hashlib
import json
import sqlite3
import zipfile
from contextlib import closing

import pytest

from app.core import exports, ownership
from app.core.backup_status import backup_status
from app.core.exports import ExportError, export_learning_data, verify_export
from app.core.model_jobs import create_job
from app.learning.practice import start_attempt
from app.learning.theory_design_contract import design_output_hash
from app.learning.theory_design_guide import attach_design_guide, load_design_guide
from app.plugins.today.tasks import create_daily_plan
from app.storage import migrations
from app.storage.database import connect_database, initialize_database
from app.storage.ownership_schema import THEORY_DESIGN_TABLES_V33
from scripts.restore_backup import restore_backup
from tests.learning_fixtures import NOW, make_plan, pool, seed_question

STAMP = NOW.isoformat()


def _snapshot(db, tables=None):
    if tables is None:
        tables = [row[0] for row in db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        )]
    return {table: [tuple(row) for row in db.execute(f'SELECT rowid,* FROM "{table}" ORDER BY rowid')]
            for table in tables}


def test_v32_migration_preserves_old_rows_rolls_back_and_reopens(tmp_path, monkeypatch):
    path = tmp_path / 'previous.db'
    with closing(connect_database(path)) as db:
        with monkeypatch.context() as old:
            old.setattr(migrations, 'CURRENT_VERSION', 32)
            initialize_database(db)
        seed_question(db, 'theory')
        task = make_plan(db, 'theory')
        # Seed the in-progress attempt in the v32 format before running current code.
        db.execute(
            'INSERT INTO attempt (id,task_id,question_version_id,entry_mode,started_at,answer_text,note) '
            "VALUES ('legacy-attempt',?,?,'daily',?,'旧草稿','旧备注')",
            (task['id'], task['question_version_id'], STAMP),
        )
        db.execute("UPDATE task SET status='in_progress',started_at=? WHERE id=?", (STAMP, task['id']))
        db.commit()
        before = _snapshot(db)
        assert len(before) == 68 and before['idempotency_record']
        register = ownership.register_theory_design_ownership

        def interrupted(connection):
            register(connection)
            raise RuntimeError('synthetic failure after ownership write')

        with monkeypatch.context() as failure:
            failure.setattr(ownership, 'register_theory_design_ownership', interrupted)
            with pytest.raises(RuntimeError, match='synthetic failure'):
                migrations.migrate(db, backup=False)
        assert _snapshot(db) == before
        assert not db.execute("SELECT 1 FROM sqlite_master WHERE name='task_design_version_key'").fetchone()
        migrations.migrate(db)
        migrated = _snapshot(db)
        assert len(migrated) == 70
        migrations.migrate(db)
        assert _snapshot(db) == migrated
    with closing(connect_database(path)) as db, closing(connect_database(next(tmp_path.glob('pre-migration-v32-*.db')))) as saved:
        assert _snapshot(saved) == before
        assert _snapshot(db) == migrated
        assert not db.execute('PRAGMA foreign_key_check').fetchall()
        for table, rows in before.items():
            if table == 'schema_version':
                assert migrated[table][:-1] == rows and migrated[table][-1][1] == 33
            elif table == 'plugin_registry':
                def unaffected(values):
                    return [row for row in values if row[1] not in {'learning', 'assessment'}]
                assert unaffected(migrated[table]) == unaffected(rows)
            else:
                assert migrated[table] == rows, table
        owners = ownership.ownership_snapshots(db)
        assert THEORY_DESIGN_TABLES_V33 <= set(owners['learning']['owns_tables'])
        assert {'theory_question_design', 'theory_design_review'} <= set(owners['assessment']['model_purposes'])


def _designs(db):
    pool(db, 2, 'theory')
    plan = create_daily_plan(db, NOW.date(), 0, 2, {}, 'synthetic-design-plan')
    for i, selected in enumerate(plan['tasks'], start=1):
        task, version = db.execute('SELECT id,question_version_id FROM task WHERE id=?', (selected['id'],)).fetchone()
        attempt = start_attempt(db, task, 'daily', NOW)
        design, job = f'design-{i}', f'job-{i}'
        create_job(db, job, job, 'theory_question_design', STAMP)
        model_input = {'source_id': design}
        config = attach_design_guide({'system_prompt': '测试用提示'}, model_input, load_design_guide())
        db.execute(
            'INSERT INTO model_request(job_id,module,config_json,input_json,prompt_hash) VALUES (?,?,?,?,?)',
            (job, 'theory_question_design', json.dumps(config), json.dumps(model_input),
             hashlib.sha256(config['system_prompt'].encode()).hexdigest()),
        )
        public = {'parts': [{'key': 'p1', 'question': f'第 {i} 个问题？'}]}
        private = {'parts': [{'key': 'p1', 'explanation': '仅用于说明'}]}
        digest = design_output_hash(public, private, 'full')
        db.execute(
            """INSERT INTO theory_task_design
               (id,task_id,question_version_id,status,generation_job_id,public_json,private_json,
                coverage_status,output_hash,created_at,updated_at)
               VALUES (?,?,?,'ready',?,?,?,'full',?,?,?)""",
            (design, task, version, job, json.dumps(public), json.dumps(private), digest, STAMP, STAMP),
        )
        yield attempt, design, digest, version


def _bind(db, attempt, design, digest):
    db.execute(
        """INSERT INTO theory_attempt_state(attempt_id,design_id,presentation,output_hash,updated_at)
           VALUES (?,?,'guided',?,?)""",
        (attempt, design, digest, STAMP),
    )


def test_sqlite_rejects_inconsistent_links_and_preserves_frozen_answers(database):
    db = database
    (attempt, design, digest, version), (_, other_design, other_hash, other_version) = list(_designs(db))
    task = db.execute('SELECT task_id FROM attempt WHERE id=?', (attempt,)).fetchone()[0]
    with pytest.raises(sqlite3.IntegrityError, match='FOREIGN KEY'):
        db.execute('UPDATE task SET question_version_id=? WHERE id=?', (other_version, task))
    with pytest.raises(sqlite3.IntegrityError, match='does not match'):
        _bind(db, attempt, other_design, other_hash)
    with pytest.raises(sqlite3.IntegrityError, match='does not match'):
        _bind(db, attempt, design, 'a' * 64)
    _bind(db, attempt, design, digest)
    with pytest.raises(sqlite3.IntegrityError, match='already exists'):
        db.execute('INSERT OR REPLACE INTO theory_attempt_state SELECT * FROM theory_attempt_state')
    with pytest.raises(sqlite3.IntegrityError, match='parent is frozen'):
        db.execute('UPDATE attempt SET question_version_id=? WHERE id=?', (other_version, attempt))
    with pytest.raises(sqlite3.IntegrityError, match='frozen'):
        db.execute("UPDATE theory_task_design SET public_json='{}' WHERE id=?", (design,))
    with pytest.raises(sqlite3.IntegrityError, match='frozen'):
        db.execute("UPDATE theory_attempt_state SET draft_note='未递增版本' WHERE attempt_id=?", (attempt,))
    db.execute("UPDATE theory_attempt_state SET revision=2, draft_note='已定稿', finalized_at=?, "
               "submission_coverage='full', submission_key='one-submit' WHERE attempt_id=?", (STAMP, attempt))
    with pytest.raises(sqlite3.IntegrityError, match='frozen'):
        db.execute("UPDATE theory_attempt_state SET revision=3,draft_note='覆盖' WHERE attempt_id=?", (attempt,))
    with pytest.raises(sqlite3.IntegrityError, match='retained'):
        db.execute('DELETE FROM theory_attempt_state WHERE attempt_id=?', (attempt,))
    assert db.execute('SELECT question_version_id FROM attempt WHERE id=?', (attempt,)).fetchone()[0] == version


def test_archive_roundtrip_preserves_both_modes_of_progress_without_assessment(database, tmp_path, monkeypatch):
    db = database
    first, second = list(_designs(db))
    for attempt, design, digest, _ in (first, second):
        _bind(db, attempt, design, digest)
        answers = json.dumps([{'part_key': 'p1', 'state': 'answered', 'answer_text': '答文 😀\n  原空格  '}])
        db.execute('UPDATE theory_attempt_state SET revision=2,answers_json=?,draft_note=? WHERE attempt_id=?',
                   (answers, '原备注', attempt))
    db.execute("UPDATE theory_attempt_state SET revision=3,finalized_at=?,submission_key='one-submit',"
               "submission_coverage='full' WHERE attempt_id=?", (STAMP, second[0]))
    db.execute("UPDATE attempt SET submitted_at=?,request_key='one-submit' WHERE id=?", (STAMP, second[0]))
    db.execute("UPDATE plugin_registry SET desired_enabled=0 WHERE plugin_id='assessment'")
    db.commit()
    frozen = _snapshot(db)
    monkeypatch.setattr('app.core.plugin_registry.importlib.import_module',
                        lambda *args: pytest.fail('restore must not load assessment or other plugins'))
    archive = export_learning_data(db, tmp_path / 'snapshot.zip', tmp_path / 'media')
    with zipfile.ZipFile(archive) as zipped:
        assert all(json.loads(zipped.read('manifest.json'))['counts'][table] == 2
                   for table in THEORY_DESIGN_TABLES_V33)
    destination = tmp_path / 'restored'
    restore_backup(archive, destination)
    with closing(connect_database(destination / 'learning.db')) as restored:
        assert _snapshot(restored) == frozen
        assert not restored.execute('PRAGMA foreign_key_check').fetchall()
        for row in restored.execute('SELECT * FROM theory_task_design'):
            assert design_output_hash(json.loads(row['public_json']), json.loads(row['private_json']),
                                      row['coverage_status']) == row['output_hash']
        for row in restored.execute('SELECT config_json,prompt_hash FROM model_request'):
            config = json.loads(row['config_json'])
            assert hashlib.sha256(config['design_guide_text'].encode()).hexdigest() == config['design_guide_sha256']
            assert hashlib.sha256(config['system_prompt'].encode()).hexdigest() == row['prompt_hash']
        restored.execute("UPDATE theory_attempt_state SET revision=3,draft_note='恢复后继续' WHERE attempt_id=?",
                         (first[0],))
        restored.commit()
    with closing(connect_database(destination / 'learning.db')) as reopened:
        assert reopened.execute('SELECT draft_note FROM theory_attempt_state WHERE attempt_id=?',
                                (first[0],)).fetchone()[0] == '恢复后继续'


def test_progress_saved_during_export_is_detected_even_with_same_counts(database, tmp_path, monkeypatch):
    db = database
    first, _ = list(_designs(db))
    _bind(db, *first[:3])
    db.commit()
    archive = tmp_path / 'backups' / 'learning-export-fixture.zip'
    export_learning_data(db, archive, tmp_path / 'media')
    assert backup_status(db, tmp_path)['records'] == 'same_counts'
    real_copy = exports.backup_database

    def concurrent_progress(connection, path):
        real_copy(connection, path)
        db.execute("UPDATE theory_attempt_state SET revision=2,draft_note='新的进度' WHERE attempt_id=?", (first[0],))
        db.commit()

    monkeypatch.setattr(exports, 'backup_database', concurrent_progress)
    export_learning_data(db, archive, tmp_path / 'media')
    assert backup_status(db, tmp_path)['records'] == 'new_records'
    assert db.execute('SELECT COUNT(*) FROM theory_attempt_state').fetchone()[0] == 1


@pytest.mark.parametrize('change', ['count', 'progress', 'previous_schema'])
def test_verifier_rejects_missing_theory_manifest_facts(database, tmp_path, change):
    good = export_learning_data(database, tmp_path / 'good.zip', tmp_path / 'media')
    invalid = tmp_path / 'invalid.zip'
    with zipfile.ZipFile(good) as original, zipfile.ZipFile(invalid, 'w') as output:
        manifest = json.loads(original.read('manifest.json'))
        if change == 'count':
            manifest['counts'].pop('theory_attempt_state')
        elif change == 'progress':
            manifest['theory_progress_sha256'] = 'a' * 64
        else:
            manifest['schema_version'] = 32
            manifest.pop('theory_progress_sha256')
        output.writestr('manifest.json', json.dumps(manifest))
        output.writestr('learning.db', original.read('learning.db'))
    with pytest.raises(ExportError, match={'count': 'counts', 'progress': 'progress', 'previous_schema': 'matching historical'}[change]):
        verify_export(invalid, tmp_path / 'check')


@pytest.mark.parametrize('corruption', ['missing_table', 'missing_owner'])
def test_export_requires_theory_tables_and_registered_owner(database, tmp_path, corruption):
    db = database
    if corruption == 'missing_table':
        db.execute('DROP TABLE theory_attempt_state')
    else:
        db.execute("UPDATE plugin_registry SET manifest_snapshot_json=replace(manifest_snapshot_json,"
                   " '\"theory_attempt_state\",', '') WHERE plugin_id='learning'")
    db.commit()
    with pytest.raises(ExportError, match='ownership'):
        export_learning_data(db, tmp_path / 'broken.zip', tmp_path / 'media')
