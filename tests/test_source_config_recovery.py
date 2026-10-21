"""Optional source bootstrap errors must not make saved learning inaccessible."""

import json

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.plugins.sources.bootstrap import load_initial_sources as real_load_initial_sources
from app.storage.database import connect_database, initialize_database


@pytest.mark.parametrize('configuration', ['{"sources": [', '{}', '{"sources": [["short"]]}'])
def test_malformed_optional_source_config_keeps_existing_database_available(tmp_path, monkeypatch, configuration):
    data_dir = tmp_path / 'app-data'
    data_dir.mkdir()
    connection = connect_database(data_dir / 'learning.db')
    initialize_database(connection)
    connection.execute(
        'INSERT INTO source(id,document_id,wiki_url,question_type) VALUES (?,?,?,?)',
        ('saved', 'SavedDoc', 'https://team.feishu.cn/docx/SavedDoc', 'theory'),
    )
    connection.commit()
    connection.close()
    config = tmp_path / 'bad-sources.json'
    config.write_text(configuration, encoding='utf-8')
    monkeypatch.setenv('LEARNING_SOURCE_CONFIG', str(config))
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources', real_load_initial_sources)

    with TestClient(app) as client:
        today = client.get('/')
        sources = client.get('/sources')
        assert today.status_code == sources.status_code == 200
        assert '本地题源配置' in today.text
        assert '题库页重新读取' in today.text
        assert '本地题源配置' in sources.text
        assert 'id="retry-source-config"' in sources.text
        assert 'href="https://team.feishu.cn/docx/SavedDoc"' in sources.text
        database = connect_database(app.state.database_path)
        try:
            assert database.execute("SELECT COUNT(*) FROM source WHERE id='saved'").fetchone()[0] == 1
        finally:
            database.close()
        headers = {'X-Requested-With': 'learning-practice'}
        rejected = client.post('/api/sources/bootstrap', headers=headers)
        assert rejected.status_code == 422
        assert '本地题源配置' in rejected.json()['detail']
        config.write_text('{"sources":[["new","NewDoc","https://team.feishu.cn/docx/NewDoc","code"]]}',
                          encoding='utf-8')
        accepted = client.post('/api/sources/bootstrap', headers=headers)
        assert accepted.status_code == 200
        assert accepted.json()['source_count'] == 2
        assert '本地题源配置未能读取' not in client.get('/sources').text
        assert 'id="retry-source-config"' not in client.get('/sources').text


@pytest.mark.parametrize('invalid_row', [
    ['unsafe', 'UnsafeDoc', 'javascript:alert(1)', 'theory'],
    ['wrong-host', 'WrongHost', 'https://example.invalid/docx/WrongHost', 'theory'],
    ['empty-user', 'EmptyUser', 'https://@team.feishu.cn/docx/EmptyUser', 'theory'],
    ['wrong-doc', 'ExpectedDoc', 'https://team.feishu.cn/docx/OtherDoc', 'theory'],
    ['valid', 'OtherDoc', 'https://team.feishu.cn/docx/OtherDoc', 'theory'],
    ['second', 'ValidDoc', 'https://team.feishu.cn/docx/ValidDoc', 'theory'],
])
def test_invalid_source_config_is_rejected_before_any_source_is_inserted(tmp_path, monkeypatch, invalid_row):
    data_dir = tmp_path / 'app-data'
    data_dir.mkdir()
    config = tmp_path / 'sources.json'
    rows = [['valid', 'ValidDoc', 'https://team.feishu.cn/docx/ValidDoc', 'code'], invalid_row]
    config.write_text(json.dumps({'sources': rows}), encoding='utf-8')
    monkeypatch.setenv('LEARNING_SOURCE_CONFIG', str(config))
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources', real_load_initial_sources)

    with TestClient(app) as client:
        assert client.get('/sources').status_code == 200
        assert '本地题源配置未能读取' in client.get('/sources').text
        database = connect_database(app.state.database_path)
        try:
            assert database.execute('SELECT COUNT(*) FROM source').fetchone()[0] == 0
        finally:
            database.close()
        response = client.post('/api/sources/bootstrap', headers={'X-Requested-With': 'learning-practice'})
        assert response.status_code == 422
        assert '本地题源配置' in response.json()['detail']


def test_initial_source_id_cannot_silently_refer_to_a_different_saved_document(tmp_path, monkeypatch):
    data_dir = tmp_path / 'app-data'
    data_dir.mkdir()
    connection = connect_database(data_dir / 'learning.db')
    initialize_database(connection)
    connection.execute('INSERT INTO source(id,document_id,wiki_url,question_type) VALUES (?,?,?,?)',
                       ('known', 'OriginalDoc', 'https://team.feishu.cn/docx/OriginalDoc', 'code'))
    connection.commit()
    connection.close()
    config = tmp_path / 'sources.json'
    config.write_text(json.dumps({'sources': [
        ['new', 'NewDoc', 'https://team.feishu.cn/docx/NewDoc', 'theory'],
        ['known', 'ChangedDoc', 'https://team.feishu.cn/docx/ChangedDoc', 'code'],
    ]}), encoding='utf-8')
    monkeypatch.setenv('LEARNING_SOURCE_CONFIG', str(config))
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources', real_load_initial_sources)

    with TestClient(app) as client:
        assert '本地题源配置未能读取' in client.get('/sources').text
        database = connect_database(app.state.database_path)
        try:
            rows = database.execute('SELECT id,document_id FROM source ORDER BY id').fetchall()
            assert [(row['id'], row['document_id']) for row in rows] == [('known', 'OriginalDoc')]
        finally:
            database.close()
        response = client.post('/api/sources/bootstrap', headers={'X-Requested-With': 'learning-practice'})
        assert response.status_code == 422


def test_initial_source_document_cannot_silently_use_a_different_saved_id(tmp_path, monkeypatch):
    data_dir = tmp_path / 'app-data'
    data_dir.mkdir()
    connection = connect_database(data_dir / 'learning.db')
    initialize_database(connection)
    connection.execute('INSERT INTO source(id,document_id,wiki_url,question_type) VALUES (?,?,?,?)',
                       ('known', 'OriginalDoc', 'https://team.feishu.cn/docx/OriginalDoc', 'code'))
    connection.commit()
    connection.close()
    config = tmp_path / 'sources.json'
    config.write_text(json.dumps({'sources': [
        ['new', 'NewDoc', 'https://team.feishu.cn/docx/NewDoc', 'theory'],
        ['changed', 'OriginalDoc', 'https://team.feishu.cn/docx/OriginalDoc', 'code'],
    ]}), encoding='utf-8')
    monkeypatch.setenv('LEARNING_SOURCE_CONFIG', str(config))
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources', real_load_initial_sources)

    with TestClient(app) as client:
        assert '本地题源配置未能读取' in client.get('/sources').text
        database = connect_database(app.state.database_path)
        try:
            rows = database.execute('SELECT id,document_id FROM source ORDER BY id').fetchall()
            assert [(row['id'], row['document_id']) for row in rows] == [('known', 'OriginalDoc')]
        finally:
            database.close()
        response = client.post('/api/sources/bootstrap', headers={'X-Requested-With': 'learning-practice'})
        assert response.status_code == 422


@pytest.mark.parametrize('saved_type,saved_identity', [('code', 'bot'), ('theory', 'user')])
def test_initial_source_cannot_silently_change_saved_type_or_identity(
    tmp_path, monkeypatch, saved_type, saved_identity,
):
    data_dir = tmp_path / 'app-data'
    data_dir.mkdir()
    connection = connect_database(data_dir / 'learning.db')
    initialize_database(connection)
    connection.execute(
        'INSERT INTO source(id,document_id,wiki_url,question_type,identity) VALUES (?,?,?,?,?)',
        ('known', 'OriginalDoc', 'https://team.feishu.cn/docx/OriginalDoc', saved_type, saved_identity),
    )
    connection.commit()
    connection.close()
    config = tmp_path / 'sources.json'
    config.write_text(json.dumps({'sources': [
        ['new', 'NewDoc', 'https://team.feishu.cn/docx/NewDoc', 'code'],
        ['known', 'OriginalDoc', 'https://team.feishu.cn/docx/OriginalDoc', 'theory'],
    ]}), encoding='utf-8')
    monkeypatch.setenv('LEARNING_SOURCE_CONFIG', str(config))
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources', real_load_initial_sources)

    with TestClient(app) as client:
        assert '本地题源配置未能读取' in client.get('/sources').text
        response = client.post('/api/sources/bootstrap', headers={'X-Requested-With': 'learning-practice'})
        assert response.status_code == 422
        database = connect_database(app.state.database_path)
        try:
            rows = database.execute('SELECT id,question_type,identity FROM source ORDER BY id').fetchall()
            assert [(row['id'], row['question_type'], row['identity']) for row in rows] == [
                ('known', saved_type, saved_identity),
            ]
        finally:
            database.close()
