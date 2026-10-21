"""Source links from old configuration or restored databases stay inert."""

import sqlite3
from dataclasses import replace
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.adapters.lark_cli import LarkCliError, LarkCliResponseError
from app.learning.sync import publish_snapshot
from app.main import app
from app.plugins.sources.sources import (
    SourceRegistrationError,
    inspect_and_register_source,
    register_source,
)
from app.storage.database import connect_database
from tests.test_docx_parser import heading
from tests.test_source_scope_upgrade import DOCX, WIKI, SourceClient
from tests.test_sync import draft


@pytest.mark.parametrize(('failure', 'status', 'message'), [
    (SourceRegistrationError('链接无效'), 422, '链接无效'),
    (LarkCliError('transport failed'), 502, '飞书来源读取失败'),
    (sqlite3.OperationalError('database is locked'), 503, '题库正在保存'),
    (RuntimeError('internal secret-shaped detail'), 500, '服务暂时出错'),
])
def test_source_registration_reports_failure_stage(monkeypatch, failure, status, message):
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources', list)
    def fail(*_args, **_kwargs):
        raise failure
    monkeypatch.setattr('app.plugins.sources.api.inspect_and_register_source', fail)
    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.post('/api/sources', json={'url': DOCX, 'question_type': 'theory'},
                               headers={'X-Requested-With': 'learning-practice'})
        assert response.status_code == status
        assert message in response.json()['detail']
        assert 'internal secret-shaped detail' not in response.text


def test_source_inspection_requires_a_document_token(database):
    client = SimpleNamespace(run_read=lambda _args: SimpleNamespace(data={'type': 'docx'}))
    with pytest.raises(LarkCliResponseError, match='token'):
        inspect_and_register_source(database, DOCX, 'theory', client=client)
    assert database.execute('SELECT COUNT(*) FROM source').fetchone()[0] == 0


def test_docx_inspection_cannot_register_a_different_document(database):
    client = SimpleNamespace(run_read=lambda _args: SimpleNamespace(data={
        'type': 'docx', 'token': 'OtherDoc',
    }))
    with pytest.raises(LarkCliResponseError, match='does not match'):
        inspect_and_register_source(database, DOCX, 'theory', client=client)
    assert database.execute('SELECT COUNT(*) FROM source').fetchone()[0] == 0


def test_docx_inspection_mismatch_reports_read_failure(monkeypatch):
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources', list)
    monkeypatch.setattr('app.plugins.sources.sources.LarkCliClient', lambda: SimpleNamespace(
        run_read=lambda _args: SimpleNamespace(data={'type': 'docx', 'token': 'OtherDoc'})))
    with TestClient(app) as client:
        response = client.post('/api/sources', json={'url': DOCX, 'question_type': 'theory'},
                               headers={'X-Requested-With': 'learning-practice'})
        assert response.status_code == 502
        with connect_database(app.state.database_path) as database:
            assert database.execute('SELECT COUNT(*) FROM source').fetchone()[0] == 0


def test_sources_page_does_not_link_unsafe_saved_urls(monkeypatch):
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources', list)
    with TestClient(app) as client:
        database = connect_database(app.state.database_path)
        try:
            for source_id, url in (
                ('safe', 'https://team.feishu.cn/wiki/SafeRoot'),
                ('script', 'javascript:alert(1)'),
                ('credentials', 'https://reader:secret@team.feishu.cn/wiki/UnsafeRoot'),
            ):
                database.execute(
                    'INSERT INTO source(id,document_id,wiki_url,question_type) VALUES (?,?,?,?)',
                    (source_id, source_id, url, 'code'),
                )
            database.commit()
            unsafe_draft = replace(draft(), source_id='script', document_id='script')
            source_blocks = [{'block_id': 'root', 'children': ['anchor-move-zero']},
                             heading('anchor-move-zero', 3, 'Move zeroes')]
            publish_snapshot(database, 'script', '1', '1', source_blocks, [unsafe_draft], 'unsafe-source')
        finally:
            database.close()

        page = client.get('/sources')
        assert page.status_code == 200
        assert 'href="https://team.feishu.cn/wiki/SafeRoot"' in page.text
        assert 'href="javascript:alert(1)"' not in page.text
        assert 'href="https://reader:secret@team.feishu.cn/wiki/UnsafeRoot"' not in page.text
        assert 'href="javascript:alert(1)#' not in page.text
        assert '<td>Move zeroes</td>' in page.text
        assert 'reader:secret' not in page.text
        assert '来源链接无效' in page.text
        assert 'id="source-identity"' in page.text
        assert page.text.count('data-repair-source data-source-type=') == 2


def test_register_source_rejects_control_characters_in_query(database):
    unsafe_url = 'https://team.feishu.cn/wiki/RootNode?track=one\nother'
    with pytest.raises(SourceRegistrationError):
        register_source(database, unsafe_url, 'RootNode', 'code')


@pytest.mark.parametrize('identity', ['bot', 'user'])
def test_existing_invalid_source_can_be_repaired_by_confirmed_registration(monkeypatch, identity):
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources', list)
    monkeypatch.setattr('app.plugins.sources.sources.LarkCliClient', SourceClient)
    with TestClient(app) as client:
        database = connect_database(app.state.database_path)
        try:
            database.execute(
                "INSERT INTO source(id,document_id,wiki_url,question_type,identity) "
                "VALUES ('legacy','RootDoc','javascript:alert(1)','theory',?)", (identity,)
            )
            database.commit()
        finally:
            database.close()

        response = client.post('/api/sources', json={'url': DOCX, 'question_type': 'theory', 'identity': identity},
                               headers={'X-Requested-With': 'learning-practice'})
        assert response.status_code == 200
        assert response.json() == {'source_id': 'legacy', 'scope': 'docx'}
        database = connect_database(app.state.database_path)
        try:
            assert database.execute("SELECT wiki_url FROM source WHERE id='legacy'").fetchone()[0] == DOCX
        finally:
            database.close()
        assert f'href="{DOCX}"' in client.get('/sources').text


@pytest.mark.parametrize('old_url,new_url,allowed', [
    ('https://reader:secret@team.feishu.cn/wiki/RootNode', WIKI, True),
    ('https://team.feishu.cn/wiki/RootNode?x=one\nother', DOCX, False),
    ('https://team.feishu.cn/wiki/OtherNode?x=one\nother', WIKI, False),
    ('https://[bad/wiki/RootNode', WIKI, True),
])
def test_repair_of_invalid_wiki_url_preserves_original_scope(database, old_url, new_url, allowed):
    database.execute('INSERT INTO source(id,document_id,wiki_url,question_type) VALUES (?,?,?,?)',
                     ('legacy', 'RootDoc', old_url, 'theory'))
    database.commit()
    if allowed:
        assert register_source(database, new_url, 'RootDoc', 'theory') == 'legacy'
    else:
        with pytest.raises(SourceRegistrationError):
            register_source(database, new_url, 'RootDoc', 'theory')
    saved = database.execute('SELECT id,wiki_url FROM source').fetchall()
    assert len(saved) == 1 and saved[0]['id'] == 'legacy'
    assert saved[0]['wiki_url'] == (new_url if allowed else old_url)
