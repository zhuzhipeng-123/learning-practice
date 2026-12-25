"""HTTP dependency consolidation preserves validation and override contracts."""

import sqlite3
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.routes.dependencies import (
    BoundedRequestKey,
    Database,
    OptionalRequestKey,
    ReadDatabase,
    RequestKey,
    WriteDatabase,
)
from app.storage.dependencies import get_database, get_readonly_database, get_write_database


@pytest.mark.parametrize('dependency', [get_database, get_write_database, get_readonly_database])
def test_database_dependency_closes_after_handler_failure(tmp_path, dependency):
    path = tmp_path / 'request.db'
    path.touch()
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(database_path=path)))
    iterator = dependency(request)
    connection = next(iterator)
    assert connection.execute('PRAGMA foreign_keys').fetchone()[0] == 1
    assert bool(connection.execute('PRAGMA query_only').fetchone()[0]) == (dependency is get_readonly_database)
    with pytest.raises(RuntimeError, match='handler failed'):
        iterator.throw(RuntimeError('handler failed'))
    with pytest.raises(sqlite3.ProgrammingError):
        connection.execute('SELECT 1')


@pytest.fixture
def dependency_app():
    app = FastAPI()

    @app.get('/required')
    def required(key: RequestKey):
        return {'key': key}

    @app.get('/bounded')
    def bounded(key: BoundedRequestKey):
        return {'key': key}

    @app.get('/optional')
    def optional(key: OptionalRequestKey = None):
        return {'key': key}

    @app.get('/databases')
    def databases(general: Database, readonly: ReadDatabase, write: WriteDatabase):
        return {'general': general, 'readonly': readonly, 'write': write}

    return app


@pytest.mark.parametrize('path,key,status', [
    ('/required', None, 422), ('/required', '', 200),
    ('/bounded', None, 422), ('/bounded', '', 422),
    ('/bounded', 'x', 200), ('/bounded', 'x' * 200, 200), ('/bounded', 'x' * 201, 422),
    ('/optional', None, 200), ('/optional', '', 200),
])
def test_request_key_contracts_remain_distinct(dependency_app, path, key, status):
    headers = {} if key is None else {'Idempotency-Key': key}
    with TestClient(dependency_app) as client:
        response = client.get(path, headers=headers)
    assert response.status_code == status
    if status == 200:
        assert response.json()['key'] == key


def test_existing_database_overrides_still_target_three_separate_dependencies(dependency_app):
    dependency_app.dependency_overrides.update({
        get_database: lambda: 'general',
        get_readonly_database: lambda: 'readonly',
        get_write_database: lambda: 'write',
    })
    with TestClient(dependency_app) as client:
        response = client.get('/databases')
    assert response.status_code == 200
    assert response.json() == {'general': 'general', 'readonly': 'readonly', 'write': 'write'}
