import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from threading import Event, Lock
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.core.exports import export_learning_data, verify_export
from app.core.ownership import register_plugin_ownership
from app.core.plugin_manifest import PluginManifest
from app.core.plugin_runtime import PluginUnavailable, bind_runtime, release_runtime, runtime_for
from app.main import app
from app.storage.database import connect_database, initialize_database
from tests.test_practice_review import seed_question


def test_sources_disabled_preserves_local_practice_and_backup(tmp_path, monkeypatch):
    root = tmp_path / 'app-data'
    root.mkdir()
    db = connect_database(root / 'learning.db')
    initialize_database(db)
    seed_question(db, 'code')
    manifest = PluginManifest('sources', '0.1.0', 'app.plugins.sources.plugin:build_plugin',
                              ('sources.public',), (), (), (), (), (), (), Path('app/plugins/sources').resolve())
    register_plugin_ownership(db, manifest)
    db.execute("UPDATE plugin_registry SET desired_enabled=0 WHERE plugin_id='sources'")
    db.commit()
    db.close()
    import importlib
    original = importlib.import_module

    def guarded(name, *args, **kwargs):
        assert not name.startswith('app.plugins.sources'), 'disabled plugin was imported'
        return original(name, *args, **kwargs)

    monkeypatch.setattr(importlib, 'import_module', guarded)
    with TestClient(app) as client:
        assert client.get('/sources').status_code in {404, 503}
        assert client.get('/api/source-status').status_code in {404, 503}
        assert client.post('/api/sources/align-all', headers={'X-Requested-With': 'learning-practice',
                                                           'Idempotency-Key': 'disabled'}).status_code in {404, 503}
        home = client.get('/')
        assert home.status_code == 200 and 'href="/sources"' not in home.text
        now = datetime.now(UTC)
        headers = {'X-Requested-With': 'learning-practice', 'Idempotency-Key': 'local-only'}
        response = client.post('/api/plans', headers=headers,
                               json={'plan_date': now.astimezone().date().isoformat(), 'code_target': 1,
                                     'theory_target': 0, 'module_quotas': {}})
        assert response.status_code == 200, response.text
        task_id = response.json()['tasks'][0]['id']
        assert client.post(f'/api/tasks/{task_id}/attempts', headers=headers,
                           json={'entry_mode': 'daily', 'started_at': now.isoformat()}).status_code == 200
        headers['Idempotency-Key'] = 'local-code'
        assert client.post(f'/api/tasks/{task_id}/code-submit', headers=headers,
                           json={'entry_mode': 'daily', 'submitted_at': now.isoformat(),
                                 'code_self_result': 'can_solve'}).status_code == 200
        with connect_database(app.state.database_path) as saved:
            archive = export_learning_data(saved, tmp_path / 'disabled.zip', root / 'media')
            assert verify_export(archive, tmp_path / 'verify')['question_count'] == 1
            assert saved.execute('SELECT COUNT(*) FROM alignment_run').fetchone()[0] == 0


def test_sources_enabled_registers_namespaced_resources_once():
    with TestClient(app) as client:
        page = client.get('/sources')
        assert page.status_code == 200
        assert '/static/plugins/sources/candidate.js' in page.text
        assert client.get('/static/plugins/sources/candidate.js').status_code == 200
        assert client.get('/static/candidate.js').status_code == 404
        assert client.get('/api/source-status').status_code == 200


def test_disabled_source_code_is_never_imported_by_clean_host(tmp_path):
    root = tmp_path / 'disabled-clean-host'
    root.mkdir()
    with closing(connect_database(root / 'learning.db')) as saved:
        initialize_database(saved)
        saved.execute("UPDATE plugin_registry SET desired_enabled=0 WHERE plugin_id='sources'")
        saved.commit()
    script = '''
import builtins, importlib
original = builtins.__import__
def guarded(name, *args, **kwargs):
    assert not name.startswith('app.plugins.sources'), name
    return original(name, *args, **kwargs)
builtins.__import__ = guarded
dynamic = importlib.import_module
def guarded_dynamic(name, *args, **kwargs):
    assert not name.startswith('app.plugins.sources'), name
    return dynamic(name, *args, **kwargs)
importlib.import_module = guarded_dynamic
from fastapi.testclient import TestClient
from app.main import app
with TestClient(app) as client:
    assert client.get('/').status_code == 200
    assert client.get('/settings').status_code == 200
    assert client.get('/sources').status_code == 404
'''
    completed = subprocess.run([sys.executable, '-c', script], capture_output=True, text=True, check=False,
                               timeout=30, env={**os.environ, 'LEARNING_DATA_DIR': str(root),
                                                'LEARNING_SOURCE_CONFIG': str(root / 'missing.json'),
                                                'AGNES_API_KEY': ''})
    assert completed.returncode == 0, completed.stdout + completed.stderr


@pytest.mark.parametrize('restart', [False, True])
def test_source_publication_rejects_response_after_effective_owner_is_gone(database, restart):
    from app.plugins.sources.source_sync import sync_registered_source
    from tests.helpers import add_source
    from tests.test_docx_parser import heading, text_block
    from tests.test_docx_reader import FakeClient

    add_source(database)
    registry = runtime_for(database)
    blocks = [heading('module', 1, 'Synthetic'), heading('question', 3, 'Late question'), text_block('reference', 'Answer')]

    class StoppedClient(FakeClient):
        def run_read(self, arguments):
            result = super().run_read(arguments)
            if not self.replies:
                release_runtime(database)
                if restart:
                    bind_runtime(database, registry)
            return result

    client = StoppedClient([{'document': {'revision_id': 1}}, {'items': blocks, 'has_more': False},
                            {'document': {'revision_id': 1}}])
    try:
        with pytest.raises(PluginUnavailable):
            sync_registered_source(database, 'source-code', client)
        assert database.execute('SELECT COUNT(*) FROM question').fetchone()[0] == 0
        assert database.execute('SELECT COUNT(*) FROM source_snapshot').fetchone()[0] == 0
    finally:
        release_runtime(database)
        bind_runtime(database, registry)


def test_queued_wiki_documents_keep_parent_runtime_and_cannot_replace_new_summary(database):
    from app.plugins.sources.source_refresh import _refresh
    from tests.helpers import add_source
    from tests.test_docx_parser import heading, text_block
    from tests.test_wiki_alignment import node

    add_source(database)
    database.execute("UPDATE source SET wiki_url='https://example.test/wiki/root',"
                     "document_id='doc-root',question_type='theory' WHERE id='source-code'")
    database.execute("INSERT INTO alignment_run(id,source_id,started_at,status,summary_json) "
                     "VALUES ('old-run','source-code',datetime('now'),'queued','{}')")
    database.commit()
    registry = runtime_for(database)
    location = database.execute('PRAGMA database_list').fetchone()[2]
    waiting, release, lock = Event(), Event(), Lock()
    reads = []
    raw = [heading('module', 2, 'Agent'), heading('question', 3, 'Synthetic question'),
           text_block('answer', 'Synthetic answer')]

    class Remote:
        def run_read(self, args):
            if args[0] == 'wiki':
                if args[1] == '+node-get':
                    return SimpleNamespace(data=node('root', child=True))
                return SimpleNamespace(data={'nodes': [node(key, 'root') for key in ('a', 'b', 'c')],
                                             'has_more': False})
            with lock:
                reads.append(tuple(args))
                if len(reads) == 3:
                    waiting.set()
            assert release.wait(10), 'synthetic document reads were never released'
            if args[2].endswith('/blocks'):
                return SimpleNamespace(data={'items': raw, 'has_more': False})
            return SimpleNamespace(data={'document': {'revision_id': 1}})

    from unittest.mock import patch
    with patch('app.plugins.sources.wiki_alignment.LarkCliClient', Remote), ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(_refresh, location, 'source-code', 'old-run')
        try:
            assert waiting.wait(10), 'three document workers did not reach the external boundary'
            release_runtime(database)
            bind_runtime(database, registry)
            database.execute("UPDATE alignment_run SET status='recoverable',summary_json=? WHERE id='old-run'",
                             ('{"new_runtime":"retained"}',))
            database.commit()
        finally:
            release.set()
        future.result(timeout=10)
    # Each of the three already dispatched documents reads three responses. The fourth never starts.
    assert len(reads) == 9
    assert database.execute('SELECT COUNT(*) FROM question_version').fetchone()[0] == 0
    saved = database.execute("SELECT status,summary_json FROM alignment_run WHERE id='old-run'").fetchone()
    assert tuple(saved) == ('recoverable', '{"new_runtime":"retained"}')


@pytest.mark.parametrize('restart_at', ['response', 'between_batches'])
def test_source_analysis_keeps_parent_owner_through_batches_and_summary(database, monkeypatch, restart_at):
    import json

    from app.plugins.sources import source_refresh
    from tests.test_model_budget_repairs import seed_candidates

    seed_candidates(database, 5, 'Synthetic reference. ' * 3000)
    database.execute("INSERT INTO sync_run(id,source_id,started_at,status,summary_json) "
                     "VALUES ('analysis-run','source-theory',datetime('now'),'complete','{}')")
    database.commit()
    registry = runtime_for(database)
    calls = []

    def restart():
        release_runtime(database)
        bind_runtime(database, registry)
        database.execute("UPDATE sync_run SET summary_json=? WHERE id='analysis-run'",
                         ('{"new_runtime":"retained"}',))
        database.commit()

    def reply(messages, **kwargs):
        context = json.loads(messages[1]['content'])
        calls.append(context)
        if restart_at == 'response':
            restart()
        return SimpleNamespace(content=json.dumps({'suggestions': [
            {'anchor_id': item['anchor_id'], 'decision': 'single', 'reason': 'Synthetic', 'parts': []}
            for item in context['candidates']]}), model='synthetic')

    original = source_refresh._save_summary

    def saved(connection, result, **kwargs):
        original(connection, result, **kwargs)
        if restart_at == 'between_batches' and result['analysis']['processed']:
            restart()

    monkeypatch.setattr(source_refresh, '_save_summary', saved)
    with pytest.raises(PluginUnavailable):
        source_refresh.analyze_alignment(database, 'source-theory', {'run_id': 'analysis-run'},
                                         SimpleNamespace(complete=reply))
    assert len(calls) == 1
    assert database.execute("SELECT summary_json FROM sync_run WHERE id='analysis-run'").fetchone()[0] == '{"new_runtime":"retained"}'
