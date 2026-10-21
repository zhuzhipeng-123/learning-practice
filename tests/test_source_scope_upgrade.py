from types import SimpleNamespace

import pytest

from app.plugins.sources.sources import (
    SourceRegistrationError,
    inspect_and_register_source,
    register_source,
)
from app.plugins.sources.wiki_alignment import align_source_tree
from tests.test_docx_parser import heading, text_block

DOCX = 'https://team.feishu.cn/docx/RootDoc'
WIKI = 'https://team.feishu.cn/wiki/RootNode'


class SourceClient:
    def __init__(self, *, partial=False):
        self.partial = partial

    def run_read(self, args):
        if args[:2] == ['drive', '+inspect']:
            return SimpleNamespace(data={'type': 'docx', 'token': 'RootDoc'})
        if args[:2] == ['wiki', '+node-get']:
            return SimpleNamespace(data=self._node('RootNode', 'RootDoc', True))
        if args[:2] == ['wiki', '+node-list']:
            return SimpleNamespace(data={'nodes': [self._node('ChildNode', 'ChildDoc', False, 'RootNode')],
                                         'has_more': self.partial, 'page_token': 'same' if self.partial else None})
        if args[:2] == ['api', 'GET']:
            document = args[2].split('/')[5]
            if args[2].endswith('/blocks'):
                blocks = [heading('module-' + document, 2, 'Topic ' + document),
                          heading('question-' + document, 3, 'Explain ' + document + '?'),
                          text_block('answer-' + document, 'Because ' + document + ' works.')]
                return SimpleNamespace(data={'items': blocks, 'has_more': False})
            return SimpleNamespace(data={'document': {'revision_id': 1}})
        raise AssertionError(args)

    @staticmethod
    def _node(token, document, has_child, parent=''):
        return {'node_token': token, 'parent_node_token': parent, 'space_id': 'space',
                'obj_token': document, 'obj_type': 'docx', 'title': token, 'has_child': has_child}


def _no_analysis(_connection, _source_id, _result):
    return {'status': 'not_needed', 'total': 0, 'processed': 0, 'suggestions': [], 'errors': []}


def test_retargeted_wiki_root_cannot_publish_a_different_document(database):
    class RetargetedRoot(SourceClient):
        def run_read(self, args):
            if args[:2] == ['wiki', '+node-get']:
                return SimpleNamespace(data=self._node('RootNode', 'OtherDoc', True))
            return super().run_read(args)

    source_id = register_source(database, WIKI, 'RootDoc', 'theory')
    summary = align_source_tree(database, source_id, _no_analysis, RetargetedRoot())

    assert summary['phase'] == 'failed'
    assert summary['failure_stage'] == 'discovery'
    assert database.execute('SELECT COUNT(*) FROM source').fetchone()[0] == 1
    assert database.execute('SELECT COUNT(*) FROM source_tree_member').fetchone()[0] == 0
    assert database.execute('SELECT COUNT(*) FROM question').fetchone()[0] == 0


def test_docx_upgrade_discovers_child_and_keeps_existing_learning_identity(database):
    client = SourceClient()
    source_id = inspect_and_register_source(database, DOCX, 'theory', client=client)
    first = align_source_tree(database, source_id, _no_analysis, client)
    assert first['phase'] == 'finished'
    original = database.execute('SELECT id,current_version_id FROM question').fetchone()
    assert original is not None
    original_bindings = database.execute('SELECT COUNT(*) FROM source_binding WHERE question_id=?',
                                         (original['id'],)).fetchone()[0]
    database.execute("INSERT INTO daily_plan(id,plan_date,timezone,created_at) "
                     "VALUES ('saved-plan','2026-09-29','Asia/Shanghai','2026-09-29T00:00:00+08:00')")
    database.execute("INSERT INTO task(id,plan_id,question_id,question_version_id,origin,target_kind,created_at) "
                     "VALUES ('saved-task','saved-plan',?,?,'daily','base','2026-09-29T00:00:00+08:00')",
                     (original['id'], original['current_version_id']))
    database.commit()

    assert inspect_and_register_source(database, WIKI, 'theory', client=client) == source_id
    second = align_source_tree(database, source_id, _no_analysis, client)

    assert second['phase'] == 'finished' and second['tree_complete']
    assert {item['path'] for item in second['documents']} == {'RootNode', 'RootNode > ChildNode'}
    assert database.execute('SELECT wiki_url FROM source WHERE id=?', (source_id,)).fetchone()[0] == WIKI
    assert database.execute('SELECT COUNT(*) FROM question WHERE id=?', (original['id'],)).fetchone()[0] == 1
    assert database.execute('SELECT COUNT(*) FROM question_version WHERE id=?',
                            (original['current_version_id'],)).fetchone()[0] == 1
    assert database.execute('SELECT question_version_id FROM task WHERE id=?',
                            ('saved-task',)).fetchone()[0] == original['current_version_id']
    assert database.execute('SELECT COUNT(*) FROM source_binding WHERE question_id=?',
                            (original['id'],)).fetchone()[0] >= original_bindings
    assert database.execute('SELECT COUNT(*) FROM question').fetchone()[0] == 2


def test_scope_upgrade_conflicts_do_not_change_existing_source(database):
    source_id = register_source(database, DOCX, 'RootDoc', 'theory')
    assert register_source(database, DOCX, 'RootDoc', 'theory') == source_id
    with pytest.raises(SourceRegistrationError, match='题型'):
        register_source(database, WIKI, 'RootDoc', 'code')
    with pytest.raises(SourceRegistrationError, match='身份'):
        register_source(database, WIKI, 'RootDoc', 'theory', 'user')
    assert database.execute('SELECT wiki_url FROM source WHERE id=?', (source_id,)).fetchone()[0] == DOCX

    assert register_source(database, WIKI, 'RootDoc', 'theory') == source_id
    assert register_source(database, WIKI, 'RootDoc', 'theory') == source_id
    for other, message in [(DOCX, '缩小'), ('https://team.feishu.cn/wiki/OtherNode', '不同')]:
        with pytest.raises(SourceRegistrationError, match=message):
            register_source(database, other, 'RootDoc', 'theory')
    assert database.execute('SELECT wiki_url FROM source WHERE id=?', (source_id,)).fetchone()[0] == WIKI


@pytest.mark.parametrize('original', [DOCX, WIKI])
def test_explicit_same_document_registration_updates_valid_saved_url(database, original):
    client = SourceClient()
    source_id = inspect_and_register_source(database, original, 'theory', client=client)
    refreshed = original + '?share=renewed'

    assert inspect_and_register_source(database, refreshed, 'theory', client=client) == source_id
    saved = database.execute('SELECT id,wiki_url FROM source WHERE document_id=?', ('RootDoc',)).fetchone()
    assert saved['id'] == source_id
    assert saved['wiki_url'] == refreshed


def test_partial_tree_after_upgrade_does_not_mark_child_missing(database):
    source_id = register_source(database, DOCX, 'RootDoc', 'theory')
    register_source(database, WIKI, 'RootDoc', 'theory')
    complete = align_source_tree(database, source_id, _no_analysis, SourceClient())
    assert complete['tree_complete']
    partial = align_source_tree(database, source_id, _no_analysis, SourceClient(partial=True))
    assert not partial['tree_complete']
    assert partial['document_changes']['missing'] == []
    assert database.execute("SELECT status FROM source_tree_member WHERE node_token='ChildNode'").fetchone()[0] == 'active'


def test_parent_discovery_does_not_replace_child_explicit_wiki_scope(database):
    from app.plugins.sources.wiki_sources import reconcile_tree

    parent_id = register_source(database, 'https://team.feishu.cn/wiki/ParentNode', 'ParentDoc', 'theory')
    child_id = register_source(database, DOCX, 'RootDoc', 'theory')
    parent = dict(database.execute('SELECT * FROM source WHERE id=?', (parent_id,)).fetchone())
    tree = {'nodes': [{**SourceClient._node('RootNode', 'RootDoc', False), 'path': 'Parent > Root'}],
            'complete': True}

    reconcile_tree(database, parent, tree)
    assert database.execute('SELECT wiki_url FROM source WHERE id=?', (child_id,)).fetchone()[0] == DOCX
    register_source(database, WIKI, 'RootDoc', 'theory')
    reconcile_tree(database, parent, tree)
    assert database.execute('SELECT wiki_url FROM source WHERE id=?', (child_id,)).fetchone()[0] == WIKI


def test_explicit_docx_survives_removal_from_parent_wiki(database, monkeypatch):
    from app.learning.sync import publish_snapshot
    from app.parsers.docx import parse_docx_blocks
    from app.plugins.sources.source_refresh import queue_source_refresh, source_status
    from app.plugins.sources.wiki_sources import reconcile_tree

    parent_id = register_source(database, 'https://team.feishu.cn/wiki/ParentNode', 'ParentDoc', 'theory')
    child_id = register_source(database, DOCX, 'RootDoc', 'theory')
    parent = dict(database.execute('SELECT * FROM source WHERE id=?', (parent_id,)).fetchone())
    root = {**SourceClient._node('ParentNode', 'ParentDoc', True), 'path': 'Parent'}
    child = {**SourceClient._node('RootNode', 'RootDoc', False, 'ParentNode'), 'path': 'Parent > Root'}
    reconcile_tree(database, parent, {'nodes': [root, child], 'complete': True})
    blocks = [heading('module', 2, 'Topic'), heading('question', 3, 'Explain?'),
              text_block('answer', 'A saved answer.')]
    parsed = parse_docx_blocks(child_id, 'RootDoc', 'theory', blocks)
    publish_snapshot(database, child_id, '1', '1', blocks, parsed.published, 'scope-test')

    for _ in range(2):
        reconcile_tree(database, parent, {'nodes': [root], 'complete': True})

    saved = database.execute('SELECT enabled,wiki_url FROM source WHERE id=?', (child_id,)).fetchone()
    assert saved['enabled'] == 1 and saved['wiki_url'] == DOCX
    assert database.execute("SELECT source_status FROM question WHERE id IN ("
                            "SELECT question_id FROM source_binding WHERE source_id=?)",
                            (child_id,)).fetchone()[0] == 'active'
    statuses = {row['id']: row for row in source_status(database)}
    assert child_id in statuses
    assert child_id not in statuses[parent_id]['member_source_ids']
    scheduled = []
    monkeypatch.setattr('app.plugins.sources.source_refresh._schedule_run',
                        lambda _location, source_id, _run_id, _note, _owner: scheduled.append(source_id))
    queue_source_refresh(database, child_id, force=True, request_key='explicit-docx-after-move')
    assert scheduled == [child_id]


def test_confirmed_registration_reenables_legacy_disabled_docx(database):
    client = SourceClient()
    source_id = inspect_and_register_source(database, DOCX, 'theory', client=client)
    database.execute('UPDATE source SET enabled=0 WHERE id=?', (source_id,))
    database.commit()

    assert inspect_and_register_source(database, DOCX, 'theory', client=client) == source_id
    assert database.execute('SELECT enabled FROM source WHERE id=?', (source_id,)).fetchone()[0] == 1


def test_source_registration_api_reports_scope_upgrade(monkeypatch):
    from fastapi.testclient import TestClient

    from app.main import app
    from app.storage.database import connect_database

    monkeypatch.setattr('app.plugins.sources.sources.LarkCliClient', SourceClient)
    headers = {'X-Requested-With': 'learning-practice'}
    with TestClient(app) as http:
        first = http.post('/api/sources', json={'url': DOCX, 'question_type': 'theory'}, headers=headers)
        upgraded = http.post('/api/sources', json={'url': WIKI, 'question_type': 'theory'}, headers=headers)
        page = http.get('/sources')
        database = connect_database(app.state.database_path)
        try:
            saved = database.execute('SELECT wiki_url FROM source WHERE id=?',
                                     (first.json()['source_id'],)).fetchone()[0]
        finally:
            database.close()
    assert first.status_code == upgraded.status_code == 200
    assert first.json()['scope'] == 'docx'
    assert upgraded.json() == {'source_id': first.json()['source_id'], 'scope': 'wiki_tree'}
    assert saved == WIKI
    assert 'Wiki 子树' in page.text and '单篇 Docx' in page.text


def test_inspection_failure_keeps_docx_scope(database):
    source_id = register_source(database, DOCX, 'RootDoc', 'theory')

    class UnsupportedClient:
        def run_read(self, _args):
            return SimpleNamespace(data={'type': 'sheet', 'token': 'RootDoc'})

    with pytest.raises(SourceRegistrationError, match='Docx'):
        inspect_and_register_source(database, WIKI, 'theory', client=UnsupportedClient())
    assert database.execute('SELECT wiki_url FROM source WHERE id=?', (source_id,)).fetchone()[0] == DOCX
    assert database.execute('SELECT COUNT(*) FROM source').fetchone()[0] == 1


def test_parent_tree_reports_identity_conflict_without_reassigning_child(database):
    from app.plugins.sources.wiki_sources import reconcile_tree

    parent_id = register_source(database, 'https://team.feishu.cn/wiki/ParentNode', 'ParentDoc', 'theory')
    child_id = register_source(database, DOCX, 'RootDoc', 'theory', 'user')
    parent = dict(database.execute('SELECT * FROM source WHERE id=?', (parent_id,)).fetchone())
    tree = {'nodes': [{**SourceClient._node('RootNode', 'RootDoc', False), 'path': 'Parent > Root'}],
            'complete': True}

    sources, changes = reconcile_tree(database, parent, tree)

    assert sources == {}
    assert len(changes['unsupported']) == 1
    assert database.execute('SELECT identity,wiki_url FROM source WHERE id=?',
                            (child_id,)).fetchone()[:] == ('user', DOCX)
