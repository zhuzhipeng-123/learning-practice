"""The resident learning kernel survives without any business implementation."""

import ast
import os
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from tests.test_practice_review import make_plan, seed_question


def test_resident_learning_has_no_business_imports():
    root = Path(__file__).resolve().parents[1]
    assert (root / 'app/learning/practice.py').is_file()
    paths = [*root.joinpath('app/learning').rglob('*.py'), root / 'app/storage/migrations.py']
    for path in paths:
        tree = ast.parse(path.read_text(encoding='utf-8'))
        for node in ast.walk(tree):
            modules = ([node.module] if isinstance(node, ast.ImportFrom) else
                       [item.name for item in node.names] if isinstance(node, ast.Import) else [])
            assert not any(name and (name == 'app.services' or name.startswith(('app.services.', 'app.plugins.')))
                           for name in modules), (path, getattr(node, 'lineno', None))


def test_learning_and_historical_migrations_work_with_business_imports_blocked(database, tmp_path):
    seed_question(database, 'code')
    task = make_plan(database, 'code')
    database.execute("INSERT INTO reflection VALUES ('reflection','2026-09-11','model','prior',1,'[]',0,'2026-09-11')")
    database.commit()
    script = '''
import builtins, sys
from pathlib import Path
from contextlib import closing
from datetime import UTC, datetime, date
original_import = builtins.__import__
def guarded(name, *args, **kwargs):
    if name == 'app.services' or name.startswith(('app.services.', 'app.plugins.')):
        raise AssertionError('business module imported: ' + name)
    return original_import(name, *args, **kwargs)
builtins.__import__ = guarded
from app.storage.database import connect_database, initialize_database
from app.learning import practice
from app.learning.review import exposed_recently
from app.core.exports import export_learning_data, verify_export
from app.domain import Submission
practice.local_today = lambda: date(2026, 9, 11)
with closing(connect_database(Path(sys.argv[1]))) as db:
    initialize_database(db)
    now = datetime(2026, 9, 11, 8, tzinfo=UTC)
    practice.start_attempt(db, sys.argv[2], 'daily', now)
    practice.expose_answer(db, sys.argv[2], now)
    result = practice.submit_code(db, Submission(sys.argv[2], 'resident', now, 'daily', code_self_result='cannot_solve'))
    assert result['review_round_id']
    assert db.execute("SELECT stale FROM reflection WHERE id='reflection'").fetchone()[0] == 1
    assert exposed_recently(db, db.execute('SELECT question_id FROM task WHERE id=?',(sys.argv[2],)).fetchone()[0], now)
    archive=export_learning_data(db, Path(sys.argv[3])/'kernel.zip', Path(sys.argv[3])/'media')
    assert verify_export(archive, Path(sys.argv[3])/'verify')['question_count'] == 1
with closing(connect_database(Path(sys.argv[3])/'fresh.db')) as fresh:
    initialize_database(fresh)
    assert fresh.execute('SELECT MAX(version) FROM schema_version').fetchone()[0] >= 19
'''
    result = subprocess.run([sys.executable, '-c', script, str(tmp_path / 'test.db'), task['id'], str(tmp_path)],
                            capture_output=True, text=True, env={**os.environ, 'AGNES_API_KEY': ''}, timeout=30, check=False)
    assert result.returncode == 0, result.stdout + result.stderr


def test_readonly_dependency_does_not_retire_or_allow_writes(database, tmp_path):
    from app.storage.dependencies import get_readonly_database
    seed_question(database, 'code')
    task = make_plan(database, 'code')
    server = FastAPI()
    server.state.database_path = tmp_path / 'test.db'

    @server.get('/read')
    def read(connection: Annotated[sqlite3.Connection, Depends(get_readonly_database)]):
        try:
            connection.execute("UPDATE task SET status='cancelled'")
        except sqlite3.OperationalError as error:
            assert 'readonly' in str(error).lower()
        else:
            raise AssertionError('read dependency allowed a write')
        return {'status': connection.execute('SELECT status FROM task WHERE id=?', (task['id'],)).fetchone()[0]}

    with TestClient(server) as client:
        assert client.get('/read').json() == {'status': 'pending'}
    assert database.execute('SELECT status FROM task WHERE id=?', (task['id'],)).fetchone()[0] == 'pending'
