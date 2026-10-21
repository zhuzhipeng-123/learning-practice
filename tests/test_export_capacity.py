import hashlib
import json
import os
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.core import exports
from app.core.exports import ExportError, export_learning_data, verify_export
from app.main import app
from app.routes import extended_api


def test_export_verification_rejects_missing_database_digest(database, tmp_path):
    good = export_learning_data(database, tmp_path / 'good.zip', tmp_path / 'media')
    forged = tmp_path / 'missing-digest.zip'
    with zipfile.ZipFile(good) as original, zipfile.ZipFile(forged, 'w') as archive:
        for name in original.namelist():
            data = original.read(name)
            if name == 'manifest.json':
                manifest = json.loads(data)
                manifest.pop('database_sha256')
                data = json.dumps(manifest).encode('utf-8')
            archive.writestr(name, data)
    with pytest.raises(ExportError, match='database hash'):
        verify_export(forged, tmp_path / 'check')


@pytest.mark.parametrize('counts', [None, {}, {'question': 0}, 'missing-current-table', 'invalid-number'])
def test_export_verification_rejects_missing_fact_counts(database, tmp_path, counts):
    good = export_learning_data(database, tmp_path / 'good.zip', tmp_path / 'media')
    forged = tmp_path / 'missing-counts.zip'
    with zipfile.ZipFile(good) as original, zipfile.ZipFile(forged, 'w') as archive:
        for name in original.namelist():
            data = original.read(name)
            if name == 'manifest.json':
                manifest = json.loads(data)
                if counts is None:
                    manifest.pop('counts')
                elif counts == 'missing-current-table':
                    manifest['counts'].pop('reference_correction_history')
                elif counts == 'invalid-number':
                    manifest['counts']['question'] = '0'
                else:
                    manifest['counts'] = counts
                data = json.dumps(manifest).encode('utf-8')
            archive.writestr(name, data)
    with pytest.raises(ExportError, match='counts'):
        verify_export(forged, tmp_path / 'check')


@pytest.mark.parametrize('schema_version', [7, 12, 18])
def test_legacy_export_formats_require_matching_historical_code(schema_version):
    counts = {table: 0 for table in exports.FACT_TABLES[:7]}
    manifest = {'schema_version': schema_version,
                'database_sha256': 'a' * 64, 'media': {}, 'counts': counts}
    with pytest.raises(ExportError, match='unsupported backup version'):
        exports._validate_manifest(manifest, {'learning.db', 'manifest.json'})


@pytest.mark.parametrize('extra_name', ['media/unlisted.bin', 'notes.txt'])
def test_export_verification_rejects_unlisted_files(database, tmp_path, extra_name):
    good = export_learning_data(database, tmp_path / 'good.zip', tmp_path / 'media')
    forged = tmp_path / 'extra-file.zip'
    with zipfile.ZipFile(good) as original, zipfile.ZipFile(forged, 'w') as archive:
        for name in original.namelist():
            archive.writestr(name, original.read(name))
        archive.writestr(extra_name, b'unlisted')
    with pytest.raises(ExportError, match='unlisted'):
        verify_export(forged, tmp_path / 'check')


@pytest.mark.parametrize('relative_path', ['.', 'folder//file.bin', 'folder/./file.bin'])
def test_export_verification_rejects_noncanonical_media_paths(database, tmp_path, relative_path):
    good = export_learning_data(database, tmp_path / 'good.zip', tmp_path / 'media')
    forged = tmp_path / 'noncanonical.zip'
    content = b'archived media'
    with zipfile.ZipFile(good) as original, zipfile.ZipFile(forged, 'w') as archive:
        for name in original.namelist():
            data = original.read(name)
            if name == 'manifest.json':
                manifest = json.loads(data)
                manifest['files']['media/' + relative_path] = {
                    'sha256': hashlib.sha256(content).hexdigest(), 'byte_size': len(content), 'kind': 'media'}
                data = json.dumps(manifest).encode('utf-8')
            archive.writestr(name, data)
        archive.writestr(f'media/{relative_path}', content)
    with pytest.raises(ExportError, match='unsafe|invalid file manifest entry'):
        verify_export(forged, tmp_path / 'check')


def test_export_refuses_9999_media_files_before_replacing_prior_backup(database, tmp_path):
    media = tmp_path / 'media'
    media.mkdir()
    destination = tmp_path / 'learning-export-prior.zip'
    export_learning_data(database, destination, media)
    prior_bytes = destination.read_bytes()
    for number in range(9999):
        (media / f'{number}.bin').write_bytes(b'x')

    with pytest.raises(ExportError, match='文件数量'):
        export_learning_data(database, destination, media)

    assert destination.read_bytes() == prior_bytes
    assert verify_export(destination, tmp_path / 'restore')['media_count'] == 0


def test_export_capacity_counts_database_manifest_and_uncompressed_media(database, tmp_path, monkeypatch):
    media = tmp_path / 'media'
    media.mkdir()
    (media / 'one.bin').write_bytes(b'A' * 100)
    (media / 'two.bin').write_bytes(b'B' * 100)
    destination = tmp_path / 'learning-export.zip'
    monkeypatch.setattr('app.core.exports.MAX_ARCHIVE_ENTRIES', 4)
    export_learning_data(database, destination, media)
    with zipfile.ZipFile(destination) as archive:
        total = sum(item.file_size for item in archive.infolist())
    assert destination.stat().st_size < total
    assert verify_export(destination, tmp_path / 'restore')['media_count'] == 2

    monkeypatch.setattr('app.core.exports.MAX_EXTRACTED_BYTES', total)
    assert verify_export(destination, tmp_path / 'restore')['media_count'] == 2
    export_learning_data(database, destination, media)
    prior_bytes = destination.read_bytes()
    monkeypatch.setattr('app.core.exports.MAX_EXTRACTED_BYTES', total - 1)
    with pytest.raises(ExportError, match='解压后容量'):
        export_learning_data(database, destination, media)
    assert destination.read_bytes() == prior_bytes
    with pytest.raises(ExportError, match='解压后容量'):
        verify_export(destination, tmp_path / 'restore')

    monkeypatch.setattr('app.core.exports.MAX_EXTRACTED_BYTES', total)
    monkeypatch.setattr('app.core.exports.MAX_ARCHIVE_ENTRIES', 3)
    with pytest.raises(ExportError, match='文件数量'):
        export_learning_data(database, destination, media)
    with pytest.raises(ExportError, match='文件数量'):
        verify_export(destination, tmp_path / 'restore')


def test_verification_rejects_oversized_compressed_manifest_before_read(tmp_path):
    archive_path = tmp_path / 'large-manifest.zip'
    with zipfile.ZipFile(archive_path, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('learning.db', b'not a database')
        archive.writestr('manifest.json', b' ' * (exports.MAX_MANIFEST_BYTES + 1))
    assert archive_path.stat().st_size < 100_000
    with pytest.raises(ExportError, match='清单.*上限'):
        verify_export(archive_path, tmp_path / 'restore')


def test_manifest_limit_applies_to_export_and_verify_without_replacing_backup(database, tmp_path, monkeypatch):
    destination = tmp_path / 'learning-export.zip'
    export_learning_data(database, destination, tmp_path / 'media')
    previous = destination.read_bytes()
    with zipfile.ZipFile(destination) as archive:
        manifest_size = archive.getinfo('manifest.json').file_size

    monkeypatch.setattr(exports, 'MAX_MANIFEST_BYTES', manifest_size)
    assert verify_export(destination, tmp_path / 'check')['question_count'] == 0
    monkeypatch.setattr(exports, 'MAX_MANIFEST_BYTES', manifest_size - 1)
    with pytest.raises(ExportError, match='清单.*上限'):
        export_learning_data(database, destination, tmp_path / 'media')
    assert destination.read_bytes() == previous
    with pytest.raises(ExportError, match='清单.*上限'):
        verify_export(destination, tmp_path / 'check')


def test_export_api_reports_capacity_and_keeps_latest_good_backup(monkeypatch):
    with TestClient(app) as client:
        headers = {'X-Requested-With': 'learning-practice'}
        good = client.post('/api/exports', headers=headers)
        assert good.status_code == 200
        monkeypatch.setattr('app.core.exports.MAX_ARCHIVE_ENTRIES', 1)
        rejected = client.post('/api/exports', headers=headers)
        assert rejected.status_code == 409
        assert '文件数量' in rejected.json()['detail']
        backups = Path(app.state.database_path).parent / 'backups'
        assert len(list(backups.glob('learning-export-*.zip'))) == 1
        monkeypatch.setattr('app.core.exports.MAX_ARCHIVE_ENTRIES', 10000)
        assert client.post('/api/exports/verify', headers=headers).status_code == 200


def test_export_api_replays_download_for_same_request_key():
    with TestClient(app) as client:
        headers = {'X-Requested-With': 'learning-practice', 'Idempotency-Key': str(uuid4())}
        first = client.post('/api/exports', headers=headers)
        replay = client.post('/api/exports', headers=headers)
        backups = Path(app.state.database_path).parent / 'backups'
        assert first.status_code == replay.status_code == 200
        assert first.content == replay.content
        assert len(list(backups.glob('learning-export-*.zip'))) == 1


def test_export_api_rejects_corrupt_replay_without_overwriting_backup():
    with TestClient(app) as client:
        headers = {'X-Requested-With': 'learning-practice', 'Idempotency-Key': str(uuid4())}
        assert client.post('/api/exports', headers=headers).status_code == 200
        backups = list((Path(app.state.database_path).parent / 'backups').glob('learning-export-*.zip'))
        assert len(backups) == 1
        backups[0].write_bytes(b'corrupted')
        replay = client.post('/api/exports', headers=headers)
        assert replay.status_code == 409
        assert backups[0].read_bytes() == b'corrupted'
        assert len(list(backups[0].parent.glob('learning-export-*.zip'))) == 1


def test_verify_latest_export_uses_newest_backup_when_names_tie_by_second():
    with TestClient(app) as client:
        headers = {'X-Requested-With': 'learning-practice'}
        response = client.post('/api/exports', headers=headers)
        assert response.status_code == 200
        backups = Path(app.state.database_path).parent / 'backups'
        original = next(backups.glob('learning-export-*.zip'))
        older = backups / 'learning-export-20260929101010-zz.zip'
        newer = backups / 'learning-export-20260929101010-aa.zip'
        older.write_bytes(b'corrupted older backup')
        newer.write_bytes(original.read_bytes())
        original.unlink()
        os.utime(older, ns=(1_000_000_000, 1_000_000_000))
        os.utime(newer, ns=(2_000_000_000, 2_000_000_000))

        verified = client.post('/api/exports/verify', headers=headers)
        assert verified.status_code == 200


def test_export_api_deduplicates_concurrent_downloads(monkeypatch):
    original_export = extended_api.export_learning_data
    calls = []

    def slow_export(*args):
        calls.append(1)
        time.sleep(0.05)
        return original_export(*args)

    monkeypatch.setattr(extended_api, 'export_learning_data', slow_export)
    headers = {'X-Requested-With': 'learning-practice', 'Idempotency-Key': str(uuid4())}
    with TestClient(app) as client, ThreadPoolExecutor(max_workers=2) as workers:
        futures = [workers.submit(client.post, '/api/exports', headers=headers) for _ in range(2)]
        first, second = [future.result() for future in futures]
        backups = Path(app.state.database_path).parent / 'backups'
        assert first.status_code == second.status_code == 200
        assert first.content == second.content
        assert len(calls) == len(list(backups.glob('learning-export-*.zip'))) == 1


def test_export_api_replays_after_service_restart():
    headers = {'X-Requested-With': 'learning-practice', 'Idempotency-Key': str(uuid4())}
    with TestClient(app) as client:
        first = client.post('/api/exports', headers=headers)
        backups = Path(app.state.database_path).parent / 'backups'
    with TestClient(app) as client:
        replay = client.post('/api/exports', headers=headers)
    assert first.status_code == replay.status_code == 200
    assert first.content == replay.content
    assert len(list(backups.glob('learning-export-*.zip'))) == 1


def test_export_api_rejects_invalid_request_key_without_creating_backup():
    with TestClient(app) as client:
        response = client.post('/api/exports', headers={'X-Requested-With': 'learning-practice',
                                                        'Idempotency-Key': '../bad'})
        backups = Path(app.state.database_path).parent / 'backups'
        assert response.status_code == 422
        assert not list(backups.glob('learning-export-*.zip'))


def test_changed_media_during_export_cannot_replace_verified_backup(database, tmp_path, monkeypatch):
    media = tmp_path / 'media'
    media.mkdir()
    attachment = media / 'one.bin'
    attachment.write_bytes(b'original')
    destination = export_learning_data(database, tmp_path / 'learning-export.zip', media)
    prior_bytes = destination.read_bytes()
    original_manifest = exports._media_manifest

    def change_after_manifest(directory):
        result = original_manifest(directory)
        attachment.write_bytes(b'changed')
        return result

    monkeypatch.setattr(exports, '_media_manifest', change_after_manifest)
    with pytest.raises(ExportError, match='media hash mismatch'):
        export_learning_data(database, destination, media)
    assert destination.read_bytes() == prior_bytes
    assert verify_export(destination, tmp_path / 'restore')['media_count'] == 1


@pytest.mark.parametrize('bad_name', ['../outside.txt', 'learning.db'])
def test_unsafe_or_duplicate_archive_entry_still_rejected(database, tmp_path, bad_name):
    good = export_learning_data(database, tmp_path / 'good.zip', tmp_path / 'media')
    forged = tmp_path / 'forged.zip'
    with zipfile.ZipFile(good) as original, zipfile.ZipFile(forged, 'w') as archive:
        for name in original.namelist():
            archive.writestr(name, original.read(name))
        if bad_name == 'learning.db':
            with pytest.warns(UserWarning, match='Duplicate name'):
                archive.writestr(bad_name, b'extra')
        else:
            archive.writestr(bad_name, b'extra')
    with pytest.raises(ExportError, match='unsafe|duplicate'):
        verify_export(forged, tmp_path / 'restore')
