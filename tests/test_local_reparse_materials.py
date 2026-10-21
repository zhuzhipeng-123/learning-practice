import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

from app.learning.learning_clock import local_today
from app.learning.materials import apply_materials, collect_materials
from app.learning.practice import start_attempt
from app.learning.sync import publish_snapshot
from app.parsers.docx import parse_docx_blocks
from app.plugins.sources.local_reparse import (
    _archived_materials,
    preview_theory_reparse,
    reparse_theory_snapshots,
)
from app.plugins.today.tasks import create_daily_plan
from tests.helpers import add_source
from tests.test_docx_parser import heading
from tests.test_structured_materials import TableMedia, native_table_blocks


def _seed_archive(database, source_id='source', table=False):
    add_source(database, source_id)
    database.execute("UPDATE source SET question_type='theory' WHERE id=?", (source_id,))
    blocks = native_table_blocks() if table else [
        heading('module', 1, 'Topic'), heading('q', 3, 'Explain this?'),
        {'block_id': 'image', 'block_type': 27, 'image': {'token': 'cell-image'}},
    ]
    draft = parse_docx_blocks(source_id, 'document-' + source_id, 'theory', blocks).published[0]
    materials = collect_materials(database, {'identity': 'bot'}, blocks, [draft], TableMedia())
    archived = apply_materials(draft, materials, blocks)
    dependencies = {key: item.get('sha256', 'missing') for key, item in materials.items()}
    first = publish_snapshot(database, source_id, '1', '1', blocks, [archived], 'old-parser', dependencies)
    version = database.execute('SELECT current_version_id FROM question WHERE id IN '
                               '(SELECT question_id FROM source_binding WHERE source_id=?)',
                               (source_id,)).fetchone()[0]
    second = publish_snapshot(database, source_id, '2', '2', blocks, [archived], 'old-parser', dependencies)
    assert first['snapshot_id'] != second['snapshot_id']
    assert database.execute('SELECT snapshot_id FROM question_version WHERE id=?', (version,)).fetchone()[0] == first['snapshot_id']
    return blocks, materials, version


def test_revision_only_change_reuses_verified_old_media_for_reparse(database):
    blocks, _, version = _seed_archive(database)
    plan = create_daily_plan(database, local_today(), 0, 1, {}, 'saved-plan')
    start_attempt(database, plan['tasks'][0]['id'], 'daily', datetime.now(UTC))
    before = {table: [tuple(row) for row in database.execute(f'SELECT * FROM {table} ORDER BY rowid')]
              for table in ('task', 'attempt', 'review_round', 'question_version')}
    preview = preview_theory_reparse(database)

    assert _archived_materials(database, 'source', blocks)['image']['status'] == 'complete'
    assert before == {table: [tuple(row) for row in database.execute(f'SELECT * FROM {table} ORDER BY rowid')]
                      for table in before}
    assert reparse_theory_snapshots(database, preview)[0]['mode'] == 'local_reparse'
    assert database.execute('SELECT material_status FROM question_version WHERE id=?', (version,)).fetchone()[0] == 'complete'
    assert database.execute('SELECT COUNT(*) FROM question_version').fetchone()[0] == 1
    assert reparse_theory_snapshots(database)[0]['changes']['added'] == []


def test_changed_token_or_dependency_cannot_reuse_old_media(database):
    blocks, materials, _ = _seed_archive(database)
    changed = [dict(block) for block in blocks]
    changed[-1] = {**changed[-1], 'image': {'token': 'other-image'}}
    assert _archived_materials(database, 'source', changed)['image']['status'] == 'pending'
    current = database.execute('SELECT snapshot_id FROM source_sync_state WHERE source_id=?', ('source',)).fetchone()[0]
    database.execute('UPDATE source_snapshot SET dependency_versions_json=? WHERE id=?',
                     (json.dumps({'image': hashlib.sha256(b'changed').hexdigest()}), current))
    assert _archived_materials(database, 'source', blocks)['image']['status'] == 'pending'
    assert materials['image']['status'] == 'complete'


def test_missing_or_corrupt_media_and_cross_source_block_are_rejected(database):
    blocks, materials, _ = _seed_archive(database, 'source-one')
    add_source(database, 'source-two')
    database.execute("UPDATE source SET question_type='theory' WHERE id='source-two'")
    publish_snapshot(database, 'source-two', '1', '1', blocks, [], 'old-parser',
                     {'image': materials['image']['sha256']})
    assert _archived_materials(database, 'source-two', blocks)['image']['status'] == 'pending'
    path = Path(database.execute('PRAGMA database_list').fetchone()[2]).parent / 'media' / materials['image']['path']
    original = path.read_bytes()
    path.write_bytes(b'corrupt')
    assert _archived_materials(database, 'source-one', blocks)['image']['status'] == 'pending'
    path.write_bytes(original)
    path.unlink()
    assert _archived_materials(database, 'source-one', blocks)['image']['status'] == 'pending'


def test_native_table_old_archive_requires_nested_file_and_frozen_hash(database):
    blocks, materials, version = _seed_archive(database, table=True)
    assert _archived_materials(database, 'source', blocks)['table']['status'] == 'complete'
    current = database.execute('SELECT snapshot_id FROM source_sync_state WHERE source_id=?', ('source',)).fetchone()[0]
    original_deps = database.execute('SELECT dependency_versions_json FROM source_snapshot WHERE id=?',
                                     (current,)).fetchone()[0]
    changed_deps = json.loads(original_deps)
    changed_deps['table'] = hashlib.sha256(b'different table').hexdigest()
    database.execute('UPDATE source_snapshot SET dependency_versions_json=? WHERE id=?',
                     (json.dumps(changed_deps), current))
    assert _archived_materials(database, 'source', blocks)['table']['status'] == 'pending'
    database.execute('UPDATE source_snapshot SET dependency_versions_json=? WHERE id=?', (original_deps, current))
    table = materials['table']
    nested = table['attachments'][0]
    path = Path(database.execute('PRAGMA database_list').fetchone()[2]).parent / 'media' / nested['path']
    path.write_bytes(b'wrong bytes')
    assert _archived_materials(database, 'source', blocks)['table']['status'] == 'pending'
    assert database.execute('SELECT material_status FROM question_version WHERE id=?', (version,)).fetchone()[0] == 'complete'
