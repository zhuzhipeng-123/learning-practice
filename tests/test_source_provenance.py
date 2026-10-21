"""Wiki child removal must respect confirmed source ownership."""

import sqlite3
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.learning.source_catalog import source_prefix
from app.learning.sync import publish_snapshot
from app.main import app
from app.parsers.docx import parse_docx_blocks
from app.plugins.sources.bootstrap import register_initial_sources
from app.plugins.sources.sources import inspect_and_register_source, register_source
from app.plugins.sources.wiki_sources import reconcile_tree
from app.storage.database import connect_database
from app.storage.migrations import CURRENT_VERSION, MIGRATION_18, migrate
from tests.helpers import remove_migrations_after
from tests.test_docx_parser import heading, text_block
from tests.test_source_scope_upgrade import SourceClient


def _tree(child=None):
    root = {**SourceClient._node('ParentNode', 'ParentDoc', True), 'path': 'Parent'}
    nodes = [root]
    if child:
        nodes.append({**SourceClient._node('ChildNode', child, False, 'ParentNode'),
                      'path': 'Parent > Child'})
    return {'nodes': nodes, 'complete': True}


def test_v17_migration_keeps_ambiguous_wiki_child_unclassified(database, tmp_path):
    parent_id = register_source(database, 'https://team.feishu.cn/wiki/ParentNode', 'ParentDoc', 'theory')
    wiki_id = register_source(database, 'https://team.feishu.cn/wiki/ChildNode', 'WikiDoc', 'theory')
    docx_id = register_source(database, 'https://team.feishu.cn/docx/DocxDoc', 'DocxDoc', 'theory')
    parent = dict(database.execute('SELECT * FROM source WHERE id=?', (parent_id,)).fetchone())
    reconcile_tree(database, parent, _tree('WikiDoc'))
    database.execute('INSERT INTO source_tree_member VALUES (?,?,?,?,?,?,?,0)',
                     (parent_id, 'DocxNode', docx_id, 'docx', 'Docx', 'Parent > Docx', 'active'))
    remove_migrations_after(database, 17)
    database.execute('DELETE FROM schema_version WHERE version>=18')
    database.commit()

    migrate(database)

    origins = {row['source_id']: row['origin'] for row in database.execute('SELECT * FROM source_provenance')}
    assert origins[parent_id] == origins[docx_id] == 'explicit'
    assert origins[wiki_id] == 'legacy_unknown'
    assert database.execute('SELECT MAX(version) FROM schema_version').fetchone()[0] == CURRENT_VERSION
    assert len(list(tmp_path.glob('pre-migration-v17-*.db'))) == 1


def test_v17_provenance_migration_rolls_back_and_keeps_backup(database, tmp_path, monkeypatch):
    source_id = register_source(database, 'https://team.feishu.cn/wiki/ParentNode', 'ParentDoc', 'theory')
    remove_migrations_after(database, 17)
    database.execute('DELETE FROM schema_version WHERE version>=18')
    database.commit()
    monkeypatch.setattr('app.storage.migrations.MIGRATION_18',
                        [*MIGRATION_18, 'INSERT INTO missing_migration_table VALUES (1)'])

    with pytest.raises(sqlite3.OperationalError, match='missing_migration_table'):
        migrate(database)

    assert database.execute('SELECT MAX(version) FROM schema_version').fetchone()[0] == 17
    assert database.execute('SELECT 1 FROM source WHERE id=?', (source_id,)).fetchone()
    assert not database.execute("SELECT 1 FROM sqlite_master WHERE name='source_provenance'").fetchone()
    assert len(list(tmp_path.glob('pre-migration-v17-*.db'))) == 1


def test_new_wiki_child_distinguishes_explicit_registration_from_discovery(database):
    parent_id = register_source(database, 'https://team.feishu.cn/wiki/ParentNode', 'ParentDoc', 'theory')
    explicit_id = register_source(database, 'https://team.feishu.cn/wiki/ChildNode', 'ChildDoc', 'theory')
    parent = dict(database.execute('SELECT * FROM source WHERE id=?', (parent_id,)).fetchone())
    reconcile_tree(database, parent, _tree('ChildDoc'))
    assert database.execute('SELECT origin FROM source_provenance WHERE source_id=?',
                            (explicit_id,)).fetchone()[0] == 'explicit'
    reconcile_tree(database, parent, _tree())
    reconcile_tree(database, parent, _tree())
    assert database.execute('SELECT enabled FROM source WHERE id=?', (explicit_id,)).fetchone()[0] == 1

    reconcile_tree(database, parent, _tree('AutoDoc'))
    auto_id = database.execute("SELECT id FROM source WHERE document_id='AutoDoc'").fetchone()[0]
    assert database.execute('SELECT origin FROM source_provenance WHERE source_id=?',
                            (auto_id,)).fetchone()[0] == 'discovered'
    reconcile_tree(database, parent, _tree())
    reconcile_tree(database, parent, _tree())
    assert database.execute('SELECT enabled FROM source WHERE id=?', (auto_id,)).fetchone()[0] == 0


def test_confirmed_registration_promotes_discovered_child(database):
    parent_id = register_source(database, 'https://team.feishu.cn/wiki/ParentNode', 'ParentDoc', 'theory')
    parent = dict(database.execute('SELECT * FROM source WHERE id=?', (parent_id,)).fetchone())
    reconcile_tree(database, parent, _tree('ChildDoc'))
    child_id = database.execute("SELECT id FROM source WHERE document_id='ChildDoc'").fetchone()[0]
    assert register_source(database, 'https://team.feishu.cn/wiki/ChildNode', 'ChildDoc', 'theory') == child_id
    reconcile_tree(database, parent, _tree())
    reconcile_tree(database, parent, _tree())
    assert database.execute('SELECT origin FROM source_provenance WHERE source_id=?',
                            (child_id,)).fetchone()[0] == 'explicit'
    assert database.execute('SELECT enabled FROM source WHERE id=?', (child_id,)).fetchone()[0] == 1


def test_initial_source_config_confirms_existing_ambiguous_source(database, monkeypatch):
    source_id = register_source(database, 'https://team.feishu.cn/wiki/ChildNode', 'ChildDoc', 'theory')
    database.execute("UPDATE source_provenance SET origin='legacy_unknown' WHERE source_id=?", (source_id,))
    database.commit()
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources', lambda: [
        (source_id, 'ChildDoc', 'https://team.feishu.cn/wiki/ChildNode', 'theory')])

    register_initial_sources(database)

    assert database.execute('SELECT origin FROM source_provenance WHERE source_id=?',
                            (source_id,)).fetchone()[0] == 'explicit'


def test_ambiguous_legacy_wiki_child_pauses_without_claiming_deletion(database):
    parent_id = register_source(database, 'https://team.feishu.cn/wiki/ParentNode', 'ParentDoc', 'theory')
    child_id = register_source(database, 'https://team.feishu.cn/wiki/ChildNode', 'ChildDoc', 'theory')
    database.execute("UPDATE source_provenance SET origin='legacy_unknown' WHERE source_id=?", (child_id,))
    parent = dict(database.execute('SELECT * FROM source WHERE id=?', (parent_id,)).fetchone())
    reconcile_tree(database, parent, _tree('ChildDoc'))
    blocks = [heading('module', 2, 'Topic'), heading('question', 3, 'What changed?'),
              text_block('answer', 'Synthetic answer.')]
    parsed = parse_docx_blocks(child_id, 'ChildDoc', 'theory', blocks)
    publish_snapshot(database, child_id, '1', '1', blocks, parsed.published, 'provenance-test')
    for _ in range(2):
        reconcile_tree(database, parent, _tree())

    assert database.execute('SELECT enabled FROM source WHERE id=?', (child_id,)).fetchone()[0] == 1
    assert database.execute('SELECT origin FROM source_provenance WHERE source_id=?',
                            (child_id,)).fetchone()[0] == 'legacy_unknown'
    assert database.execute('SELECT missing_count FROM source_tree_member WHERE source_id=?',
                            (child_id,)).fetchone()[0] == 2
    assert database.execute('SELECT source_status FROM question WHERE id IN ('
                            'SELECT question_id FROM source_binding WHERE source_id=?)',
                            (child_id,)).fetchone()[0] == 'missing_pending'


def test_ambiguous_source_page_can_confirm_independent_entry(monkeypatch):
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources', list)

    class InspectChild:
        def run_read(self, _args):
            return SimpleNamespace(data={'type': 'docx', 'token': 'ChildDoc'})

    monkeypatch.setattr('app.plugins.sources.sources.LarkCliClient', InspectChild)
    child_url = 'https://team.feishu.cn/wiki/ChildNode'
    with TestClient(app) as client:
        database = connect_database(app.state.database_path)
        try:
            parent_id = register_source(database, 'https://team.feishu.cn/wiki/ParentNode', 'ParentDoc', 'theory')
            child_id = register_source(database, child_url, 'ChildDoc', 'theory')
            database.execute("UPDATE source_provenance SET origin='legacy_unknown' WHERE source_id=?", (child_id,))
            database.commit()
            parent = dict(database.execute('SELECT * FROM source WHERE id=?', (parent_id,)).fetchone())
            reconcile_tree(database, parent, _tree('ChildDoc'))
            reconcile_tree(database, parent, _tree())
            page = client.get('/sources')
            assert page.status_code == 200
            assert '确认独立来源' in page.text
            assert f'data-source-url="{child_url}"' in page.text
            confirmed = client.post('/api/sources', json={'url': child_url, 'question_type': 'theory'},
                                    headers={'X-Requested-With': 'learning-practice'})
            assert confirmed.status_code == 200
            assert confirmed.json()['source_id'] == child_id
            assert database.execute('SELECT origin FROM source_provenance WHERE source_id=?',
                                    (child_id,)).fetchone()[0] == 'explicit'
            assert '确认独立来源' not in client.get('/sources').text
        finally:
            database.close()


def test_legacy_wiki_child_can_be_confirmed_as_independent_docx(database, monkeypatch):
    from app.plugins.sources.source_refresh import queue_source_refresh, source_status

    parent_id = register_source(database, 'https://team.feishu.cn/wiki/ParentNode', 'ParentDoc', 'theory')
    child_id = register_source(database, 'https://team.feishu.cn/wiki/ChildNode', 'ChildDoc', 'theory')
    database.execute("UPDATE source_provenance SET origin='legacy_unknown' WHERE source_id=?", (child_id,))
    parent = dict(database.execute('SELECT * FROM source WHERE id=?', (parent_id,)).fetchone())
    reconcile_tree(database, parent, _tree('ChildDoc'))
    blocks = [heading('module', 2, 'Topic'), heading('question', 3, 'Why?'),
              text_block('answer', 'Synthetic explanation.')]
    draft = parse_docx_blocks(child_id, 'ChildDoc', 'theory', blocks)
    publish_snapshot(database, child_id, '1', '1', blocks, draft.published, 'provenance-test')
    before = database.execute('SELECT id,current_version_id FROM question WHERE id IN ('
                              'SELECT question_id FROM source_binding WHERE source_id=?)',
                              (child_id,)).fetchone()[:]

    class InspectChild:
        def run_read(self, _args):
            return SimpleNamespace(data={'type': 'docx', 'token': 'ChildDoc'})

    docx_url = 'https://team.feishu.cn/docx/ChildDoc'
    assert inspect_and_register_source(database, docx_url, 'theory', client=InspectChild()) == child_id
    source = database.execute('SELECT wiki_url,enabled FROM source WHERE id=?', (child_id,)).fetchone()
    assert source['wiki_url'] == docx_url and source['enabled'] == 1
    assert database.execute('SELECT origin FROM source_provenance WHERE source_id=?',
                            (child_id,)).fetchone()[0] == 'explicit'
    assert database.execute('SELECT id,current_version_id FROM question WHERE id=?',
                            (before[0],)).fetchone()[:] == before
    assert child_id in {row['id'] for row in source_status(database)}

    # A confirmed Docx keeps Wiki membership for provenance, but owns its sync.
    owned, _ = reconcile_tree(database, parent, _tree('ChildDoc'))
    assert child_id not in owned
    assert source_prefix(database, child_id) == ''
    statuses = {row['id']: row for row in source_status(database)}
    assert child_id not in statuses[parent_id]['member_source_ids']

    scheduled = []
    monkeypatch.setattr('app.plugins.sources.source_refresh._schedule_run',
                        lambda _location, source_id, _run_id, _note, _owner: scheduled.append(source_id))
    queue_source_refresh(database, child_id, force=True, request_key='independent-child')
    assert scheduled == [child_id]
    queue_source_refresh(database, force=True, request_key='whole-tree')
    members = {row[0] for row in database.execute(
        'SELECT source_id FROM alignment_request_run WHERE request_key=?', ('whole-tree',))}
    assert members == {parent_id, child_id}
