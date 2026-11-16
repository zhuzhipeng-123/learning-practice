import json
import sqlite3
import stat
import zipfile
from dataclasses import replace
from datetime import UTC, datetime

import pytest

from app.core import exports
from app.core.assets import register_asset_bytes
from app.core.exports import ExportError, export_learning_data, verify_export
from app.core.ownership import OwnershipError, register_plugin_ownership
from app.core.plugin_manifest import PluginManifest
from app.domain import Submission
from app.learning.interview import add_turn, start_session
from app.learning.practice import submit_code
from app.storage.database import connect_database, initialize_database
from app.storage.migrations import CURRENT_VERSION, MIGRATION_19, migrate
from app.storage.ownership_schema import TABLES_V18
from scripts.restore_backup import restore_backup
from tests.learning_fixtures import make_plan, seed_question


def synthetic_owner(database, tmp_path):
    database.execute('CREATE TABLE synthetic_note (id TEXT PRIMARY KEY, body TEXT NOT NULL)')
    database.execute("INSERT INTO synthetic_note VALUES ('original','Retained plugin data')")
    database.commit()
    manifest = PluginManifest(id='synthetic', version='0.1.0',
                              entrypoint='app.plugins.synthetic.plugin:build_plugin',
                              provides=('synthetic.public',), requires=(), optional=(),
                              owns_tables=('synthetic_note',), asset_prefixes=('synthetic/assets',),
                              model_purposes=('synthetic_opening',), navigation=(), directory=tmp_path)
    register_plugin_ownership(database, manifest)
    return manifest


def rewrite_manifest(source, destination, change):
    with zipfile.ZipFile(source) as original, zipfile.ZipFile(destination, 'w') as forged:
        for name in original.namelist():
            data = original.read(name)
            if name == 'manifest.json':
                value = json.loads(data)
                change(value)
                data = json.dumps(value).encode()
            forged.writestr(name, data)


def test_v18_upgrade_preserves_every_old_table_row_and_makes_backup(tmp_path, monkeypatch):
    database = connect_database(tmp_path / 'v18.db')
    with monkeypatch.context() as old_code:
        old_code.setattr('app.storage.migrations.CURRENT_VERSION', 18)
        initialize_database(database)
    seed_question(database, 'code')
    task = make_plan(database, 'code')
    now = datetime(2026, 9, 11, 1, tzinfo=UTC)
    session = start_session(database, task['id'], now)
    # Start the attempt using the v18 row format before migrating its saved facts.
    database.execute(
        "INSERT INTO attempt(id,task_id,question_version_id,entry_mode,started_at) VALUES ('v18-attempt',?,?,'daily',?)",
        (task['id'], task['question_version_id'], now.isoformat()),
    )
    database.execute("UPDATE task SET status='in_progress',started_at=? WHERE id=?", (now.isoformat(), task['id']))
    database.commit()
    submit_code(database, Submission(task['id'], 'v18-code-answer', now, 'daily',
                                     code_self_result='cannot_solve', mastery_level='unknown', note='Preserve old note'))
    add_turn(database, session, 'user', 'Preserve old interview answer', now)
    before = {name: [tuple(row) for row in database.execute(f'SELECT * FROM "{name}" ORDER BY rowid')]
              for name in TABLES_V18 if name != 'schema_version'}
    migrate(database)
    assert database.execute('SELECT MAX(version) FROM schema_version').fetchone()[0] == CURRENT_VERSION
    assert len(list(tmp_path.glob('pre-migration-v18-*.db'))) == 1
    for name, rows in before.items():
        assert [tuple(row) for row in database.execute(f'SELECT * FROM "{name}" ORDER BY rowid')] == rows
    assert {row[0] for row in database.execute('SELECT plugin_id FROM plugin_registry')} == {
        'core', 'learning', 'sources', 'today', 'free_practice', 'review',
        'assessment', 'knowledge_interview', 'reflection', 'wiki','career','career_interview','career_wiki'}
    database.close()


def test_v19_failure_rolls_back_new_tables_and_preserves_old_database(tmp_path, monkeypatch):
    database = connect_database(tmp_path / 'v18.db')
    with monkeypatch.context() as old_code:
        old_code.setattr('app.storage.migrations.CURRENT_VERSION', 18)
        initialize_database(database)
    seed_question(database, 'code')
    monkeypatch.setattr('app.storage.migrations.MIGRATION_19', [*MIGRATION_19, 'INSERT INTO absent_table VALUES (1)'])
    with pytest.raises(sqlite3.OperationalError, match='absent_table'):
        migrate(database)
    assert database.execute('SELECT MAX(version) FROM schema_version').fetchone()[0] == 18
    assert database.execute('SELECT COUNT(*) FROM question').fetchone()[0] == 1
    assert not database.execute("SELECT 1 FROM sqlite_master WHERE name='plugin_registry'").fetchone()
    assert len(list(tmp_path.glob('pre-migration-v18-*.db'))) == 1
    database.close()


def test_disabled_missing_plugin_keeps_all_tables_and_historical_assets_in_restore(database, tmp_path, monkeypatch):
    manifest = synthetic_owner(database, tmp_path)
    first = register_asset_bytes(database, manifest.id, b'%PDF synthetic first')
    second = register_asset_bytes(database, manifest.id, b'%PDF synthetic later')
    database.execute("UPDATE plugin_registry SET desired_enabled=0 WHERE plugin_id='synthetic'")
    database.commit()
    monkeypatch.setattr('app.core.plugin_registry.importlib.import_module',
                        lambda *args: pytest.fail('backup must not import plugin code'))
    archive = export_learning_data(database, tmp_path / 'complete.zip', tmp_path / 'media')
    with zipfile.ZipFile(archive) as saved:
        saved_manifest = json.loads(saved.read('manifest.json'))
        assert saved_manifest['format_version'] == 2
        assert saved_manifest['counts']['synthetic_note'] == 1
        assert saved_manifest['counts']['plugin_asset'] == 2
        assert 'entrypoint' not in database.execute("SELECT manifest_snapshot_json FROM plugin_registry WHERE plugin_id='synthetic'").fetchone()[0]
    destination = tmp_path / 'new-restored-directory'
    result = restore_backup(archive, destination)
    assert result['asset_count'] == 2
    with connect_database(destination / 'learning.db') as restored:
        assert restored.execute('SELECT body FROM synthetic_note').fetchone()[0] == 'Retained plugin data'
        assert restored.execute("SELECT desired_enabled FROM plugin_registry WHERE plugin_id='synthetic'").fetchone()[0] == 0
        for asset_id, expected in ((first, b'%PDF synthetic first'), (second, b'%PDF synthetic later')):
            row = restored.execute('SELECT * FROM plugin_asset WHERE id=?', (asset_id,)).fetchone()
            assert (destination / row['relative_path']).read_bytes() == expected


def test_registration_refresh_retains_old_ownership_and_disabled_desire(database, tmp_path):
    manifest = synthetic_owner(database, tmp_path)
    database.execute("UPDATE plugin_registry SET desired_enabled=0 WHERE plugin_id='synthetic'")
    database.commit()
    newer = replace(manifest, version='0.2.0', owns_tables=(), asset_prefixes=(), model_purposes=())
    register_plugin_ownership(database, newer)
    row = database.execute("SELECT * FROM plugin_registry WHERE plugin_id='synthetic'").fetchone()
    snapshot = json.loads(row['manifest_snapshot_json'])
    assert row['desired_enabled'] == 0 and snapshot['owns_tables'] == ['synthetic_note']
    assert snapshot['asset_prefixes'] == ['synthetic/assets'] and snapshot['model_purposes'] == ['synthetic_opening']
    revision = row['revision']
    register_plugin_ownership(database, newer)
    assert database.execute("SELECT revision FROM plugin_registry WHERE plugin_id='synthetic'").fetchone()[0] == revision


@pytest.mark.parametrize('prefix', ['synthetic/ASSETS', 'synthetic/secret-assets'])
def test_registration_rejects_prefixes_that_cannot_round_trip_backup(database, tmp_path, prefix):
    manifest = synthetic_owner(database, tmp_path)
    register_asset_bytes(database, 'synthetic', b'original')
    before = tuple(database.execute("SELECT * FROM plugin_registry WHERE plugin_id='synthetic'").fetchone())
    with pytest.raises(OwnershipError):
        register_plugin_ownership(database, replace(manifest, asset_prefixes=(prefix,)))
    assert tuple(database.execute("SELECT * FROM plugin_registry WHERE plugin_id='synthetic'").fetchone()) == before
    assert database.execute('SELECT COUNT(*) FROM plugin_asset').fetchone()[0] == 1
    assert verify_export(export_learning_data(database, tmp_path / 'safe.zip', tmp_path / 'media'),
                         tmp_path / 'verify')['asset_count'] == 1


@pytest.mark.parametrize('operation', ["UPDATE plugin_asset SET byte_size=0", 'DELETE FROM plugin_asset'])
def test_registered_asset_metadata_cannot_be_mutated(database, tmp_path, operation):
    synthetic_owner(database, tmp_path)
    register_asset_bytes(database, 'synthetic', b'original')
    with pytest.raises(sqlite3.IntegrityError, match='immutable'):
        database.execute(operation)


def test_same_frozen_bytes_reuse_asset_without_overwriting_corruption(database, tmp_path):
    synthetic_owner(database, tmp_path)
    first = register_asset_bytes(database, 'synthetic', b'original')
    assert register_asset_bytes(database, 'synthetic', b'original') == first
    row = database.execute('SELECT relative_path FROM plugin_asset WHERE id=?', (first,)).fetchone()
    path = tmp_path / row[0]
    path.write_bytes(b'corrupted file')
    with pytest.raises(OwnershipError, match='immutable asset'):
        register_asset_bytes(database, 'synthetic', b'original')
    assert path.read_bytes() == b'corrupted file'


@pytest.mark.parametrize('field,value', [
    ('owns_tables', ['question; DROP TABLE question']), ('asset_prefixes', ['../outside']),
    ('entrypoint', 'os:system'),
])
def test_untrusted_saved_ownership_cannot_control_sql_or_paths(database, tmp_path, field, value):
    synthetic_owner(database, tmp_path)
    row = database.execute("SELECT manifest_snapshot_json FROM plugin_registry WHERE plugin_id='synthetic'").fetchone()
    snapshot = json.loads(row[0])
    snapshot[field] = value
    database.execute("UPDATE plugin_registry SET manifest_snapshot_json=? WHERE plugin_id='synthetic'", (json.dumps(snapshot),))
    database.commit()
    with pytest.raises(ExportError, match='ownership'):
        export_learning_data(database, tmp_path / 'bad.zip', tmp_path / 'media')
    assert database.execute('SELECT COUNT(*) FROM question').fetchone()[0] == 0


@pytest.mark.parametrize('failure', ['missing', 'modified'])
def test_missing_or_changed_historical_asset_cannot_replace_good_backup(database, tmp_path, failure):
    synthetic_owner(database, tmp_path)
    asset = register_asset_bytes(database, 'synthetic', b'original')
    destination = export_learning_data(database, tmp_path / 'good.zip', tmp_path / 'media')
    original = destination.read_bytes()
    relative = database.execute('SELECT relative_path FROM plugin_asset WHERE id=?', (asset,)).fetchone()[0]
    if failure == 'missing':
        (tmp_path / relative).unlink()
    else:
        (tmp_path / relative).write_bytes(b'changed!')
    with pytest.raises(ExportError, match='asset'):
        export_learning_data(database, destination, tmp_path / 'media')
    assert destination.read_bytes() == original


def test_manifest_cannot_omit_an_owned_disabled_table(database, tmp_path):
    synthetic_owner(database, tmp_path)
    good = export_learning_data(database, tmp_path / 'good.zip', tmp_path / 'media')
    forged = tmp_path / 'missing-count.zip'
    rewrite_manifest(good, forged, lambda value: value['counts'].pop('synthetic_note'))
    with pytest.raises(ExportError, match='counts'):
        verify_export(forged, tmp_path / 'verify')


@pytest.mark.parametrize('field,value', [('byte_size', 0), ('sha256', 'a' * 64), ('kind', 'media')])
def test_asset_file_manifest_must_match_frozen_registry(database, tmp_path, field, value):
    synthetic_owner(database, tmp_path)
    register_asset_bytes(database, 'synthetic', b'original')
    good = export_learning_data(database, tmp_path / 'good.zip', tmp_path / 'media')
    forged = tmp_path / 'forged.zip'

    def change(manifest):
        next(iter(manifest['files'].values()))[field] = value

    rewrite_manifest(good, forged, change)
    with pytest.raises(ExportError):
        verify_export(forged, tmp_path / 'verify')


def test_concurrent_asset_created_after_database_snapshot_is_not_mixed_in(database, tmp_path, monkeypatch):
    synthetic_owner(database, tmp_path)
    register_asset_bytes(database, 'synthetic', b'frozen historical asset')
    original = exports.backup_database

    def freeze_then_import(source, destination):
        original(source, destination)
        register_asset_bytes(source, 'synthetic', b'concurrent later asset')

    monkeypatch.setattr(exports, 'backup_database', freeze_then_import)
    archive = export_learning_data(database, tmp_path / 'snapshot.zip', tmp_path / 'media')
    assert database.execute('SELECT COUNT(*) FROM plugin_asset').fetchone()[0] == 2
    assert verify_export(archive, tmp_path / 'verify')['asset_count'] == 1


@pytest.mark.parametrize('unsafe', ['symlink', 'reparse', 'case-collision', 'windows-device', 'windows-character'])
def test_backup_rejects_links_and_nonportable_duplicate_paths(database, tmp_path, unsafe):
    good = export_learning_data(database, tmp_path / 'good.zip', tmp_path / 'media')
    forged = tmp_path / 'unsafe.zip'
    with zipfile.ZipFile(good) as original, zipfile.ZipFile(forged, 'w') as saved:
        for name in original.namelist():
            saved.writestr(name, original.read(name))
        info = zipfile.ZipInfo('media/link.bin')
        if unsafe == 'symlink':
            info.create_system = 3
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
        elif unsafe == 'reparse':
            info.external_attr = 0x400
        elif unsafe == 'case-collision':
            saved.writestr('Media/link.bin', b'one')
        elif unsafe == 'windows-device':
            info.filename = 'media/CON'
        else:
            info.filename = 'media/name?changed.bin'
        saved.writestr(info, b'bad')
    with pytest.raises(ExportError):
        verify_export(forged, tmp_path / 'verify')
