import sqlite3
from collections.abc import Iterator
from pathlib import Path

from fastapi import Request

from app.storage.database import connect_database


def get_database(request: Request) -> Iterator[sqlite3.Connection]:
    """Give each request its own SQLite connection and always close it."""
    database_path: Path = request.app.state.database_path
    connection = connect_database(database_path)
    try:
        from app.learning.lifecycle import retire_expired
        retire_expired(connection)
        yield connection
    finally:
        connection.close()


def get_readonly_database(request: Request) -> Iterator[sqlite3.Connection]:
    """Read saved evidence without migration, retirement or any other write."""
    path = Path(request.app.state.database_path).resolve()
    connection = sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, check_same_thread=False, timeout=10)
    connection.row_factory = sqlite3.Row
    connection.execute('PRAGMA foreign_keys=ON')
    connection.execute('PRAGMA query_only=ON')
    try:
        yield connection
    finally:
        connection.close()


def get_write_database(request: Request) -> Iterator[sqlite3.Connection]:
    """Allow an explicit business transaction without unrelated maintenance writes."""
    connection = connect_database(request.app.state.database_path)
    try:
        yield connection
    finally:
        connection.close()
