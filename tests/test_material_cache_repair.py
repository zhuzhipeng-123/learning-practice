from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from app.core.exports import ExportError, export_learning_data, verify_export
from app.learning.materials import _collect_one
from tests.service_fixtures import TableResources
from tests.source_fixtures import native_table_blocks
from tests.sync_fixtures import full_sync

IMAGE_BYTES = b'\x89PNG\r\n\x1a\nsynthetic-image-content'
IMAGE_BLOCK = {'block_id': 'image', 'block_type': 27, 'image': {'token': 'image-token'}}
SHEET_BLOCK = {'block_id': 'sheet', 'block_type': 30, 'sheet': {'token': 'book_sheet'}}


class ImageClient:
    def download_media(self, token, output, identity):
        output.write_bytes(IMAGE_BYTES)


def collect_image(root):
    return _collect_one(IMAGE_BLOCK, root, {'identity': 'bot'}, ImageClient())


def test_healthy_image_cache_is_reused(tmp_path, monkeypatch):
    first = collect_image(tmp_path)
    destination = tmp_path / first['path']
    assert first['status'] == 'complete'

    def should_not_replace(*args):
        raise AssertionError('healthy cache was rewritten')

    monkeypatch.setattr('os.replace', should_not_replace)
    second = collect_image(tmp_path)
    assert second['status'] == 'complete'
    assert destination.read_bytes() == IMAGE_BYTES


@pytest.mark.parametrize('corrupt', [b'', b'\x89PNG\r\n', b'different-content'])
def test_corrupt_image_cache_is_repaired_before_complete(tmp_path, corrupt):
    first = collect_image(tmp_path)
    destination = tmp_path / first['path']
    destination.write_bytes(corrupt)

    repaired = collect_image(tmp_path)

    assert repaired['status'] == 'complete'
    assert repaired['sha256'] == first['sha256']
    assert destination.read_bytes() == IMAGE_BYTES
    assert not list(tmp_path.glob('archive-*'))


def test_failed_replace_keeps_material_pending_and_other_files(tmp_path, monkeypatch):
    first = collect_image(tmp_path)
    destination = tmp_path / first['path']
    destination.write_bytes(b'broken')
    unrelated = tmp_path / 'unrelated.png'
    unrelated.write_bytes(b'unrelated')

    def denied(*args):
        raise PermissionError('synthetic denied replace')

    monkeypatch.setattr('os.replace', denied)
    result = collect_image(tmp_path)
    assert result['status'] != 'complete'
    assert 'error' in result
    assert destination.read_bytes() == b'broken'
    assert unrelated.read_bytes() == b'unrelated'
    assert not list(tmp_path.glob('archive-*'))


def test_concurrent_same_digest_collects_leave_complete_file(tmp_path):
    first = collect_image(tmp_path)
    destination = tmp_path / first['path']
    destination.write_bytes(b'broken')
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: collect_image(tmp_path), range(8)))
    assert all(item['status'] == 'complete' for item in results), results
    assert destination.read_bytes() == IMAGE_BYTES
    assert not list(tmp_path.glob('archive-*'))


def test_repaired_nested_image_and_sheet_pass_sync_and_export(database, monkeypatch, tmp_path):
    blocks = native_table_blocks()
    blocks[9]['children'].append('sheet')
    blocks.append(SHEET_BLOCK)
    client = TableResources()
    assert full_sync(database, monkeypatch, blocks, client)['partial'] is False
    media = Path(database.execute('PRAGMA database_list').fetchone()[2]).parent / 'media'
    original = {path.name: path.read_bytes() for path in media.iterdir() if path.is_file()}
    assert len(original) == 2
    for path in media.iterdir():
        path.write_bytes(b'broken')

    def denied(*args):
        raise PermissionError('synthetic denied replace')

    with monkeypatch.context() as patch:
        patch.setattr('os.replace', denied)
        blocked = full_sync(database, monkeypatch, blocks, client)
    assert blocked['partial'] is True
    assert blocked['material_failures'] > 0
    with pytest.raises(ExportError, match='附件哈希不匹配'):
        export_learning_data(database, tmp_path / 'blocked.zip', media)
    assert not (tmp_path / 'blocked.zip').exists()

    refreshed = full_sync(database, monkeypatch, blocks, client)

    assert refreshed['partial'] is False
    assert {path.name: path.read_bytes() for path in media.iterdir() if path.is_file()} == original
    archive = export_learning_data(database, tmp_path / 'repaired.zip', media)
    assert verify_export(archive, tmp_path / 'restore')['media_count'] == 2
