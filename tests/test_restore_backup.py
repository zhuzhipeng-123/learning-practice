import sqlite3
import zipfile

import pytest

from app.core.exports import ExportError, export_learning_data
from scripts.restore_backup import restore_backup


def archive_for(database, tmp_path):
    media = tmp_path / 'media'
    media.mkdir()
    (media / 'fixture.bin').write_bytes(b'archived bytes')
    return export_learning_data(database, tmp_path / 'backup.zip', media)


def test_recovery_preserves_database_and_all_archived_bytes(database, tmp_path):
    archive = archive_for(database, tmp_path)
    destination = tmp_path / 'recovered'
    result = restore_backup(archive, destination)
    with zipfile.ZipFile(archive) as saved:
        assert (destination / 'learning.db').read_bytes() == saved.read('learning.db')
    assert (destination / 'media/fixture.bin').read_bytes() == b'archived bytes'
    assert result == {'question_count': 0, 'media_count': 1, 'asset_count': 0}
    with sqlite3.connect(destination / 'learning.db') as recovered:
        assert recovered.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
        recovered.execute("INSERT INTO reflection(id,activity_date,author,content,version,created_at) "
                          "VALUES ('restored-reflection','2026-10-02','user','Restored',1,'2026-10-02T00:00:00Z')")
    assert database.execute('SELECT count(*) FROM reflection').fetchone()[0] == 0


@pytest.mark.parametrize('relative', ['', 'child'])
def test_recovery_never_targets_active_learning_data(database, tmp_path, monkeypatch, relative):
    active = tmp_path / 'active'
    monkeypatch.setenv('LEARNING_DATA_DIR', str(active))
    archive = archive_for(database, tmp_path)
    with pytest.raises(ExportError, match='active learning data'):
        restore_backup(archive, active / relative)
    assert not active.exists()


def test_recovery_never_replaces_existing_directory(database, tmp_path):
    archive = archive_for(database, tmp_path)
    destination = tmp_path / 'existing'
    destination.mkdir()
    marker = destination / 'keep.txt'
    marker.write_text('Keep me')
    with pytest.raises(ExportError, match='already exists'):
        restore_backup(archive, destination)
    assert marker.read_text() == 'Keep me'


def test_invalid_archive_leaves_no_destination(tmp_path):
    archive = tmp_path / 'invalid.zip'
    with zipfile.ZipFile(archive, 'w') as saved:
        saved.writestr('../escape.txt', 'bad')
    destination = tmp_path / 'recovered'
    with pytest.raises(ExportError):
        restore_backup(archive, destination)
    assert not destination.exists()
    assert not list(tmp_path.glob('restore-*'))


def test_destination_created_during_verification_is_preserved(database, tmp_path, monkeypatch):
    archive = archive_for(database, tmp_path)
    destination = tmp_path / 'recovered'
    from scripts import restore_backup as recovery
    original_verify = recovery.verify_export

    def verify_then_create(*args):
        result = original_verify(*args)
        destination.mkdir()
        (destination / 'keep.txt').write_text('Concurrent content')
        return result

    monkeypatch.setattr(recovery, 'verify_export', verify_then_create)
    with pytest.raises(FileExistsError):
        restore_backup(archive, destination)
    assert (destination / 'keep.txt').read_text() == 'Concurrent content'
    assert not (destination / 'learning.db').exists()


def test_recovery_uses_verified_copy_when_original_archive_changes(database, tmp_path, monkeypatch):
    archive = archive_for(database, tmp_path)
    destination = tmp_path / 'recovered'
    from scripts import restore_backup as recovery
    original_verify = recovery.verify_export

    def verify_then_change(*args):
        result = original_verify(*args)
        archive.write_bytes(b'Changed after verification')
        return result

    monkeypatch.setattr(recovery, 'verify_export', verify_then_change)
    restore_backup(archive, destination)
    assert (destination / 'media/fixture.bin').read_bytes() == b'archived bytes'
