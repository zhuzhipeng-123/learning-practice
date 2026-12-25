import sqlite3
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

from fastapi import Request

from app.storage.database import connect_database


def get_database(request: Request) -> Iterator[sqlite3.Connection]:
    """Give each request its own SQLite connection and always close it."""
    with closing(connect_database(request.app.state.database_path)) as connection:
        yield connection


def get_readonly_database(request: Request) -> Iterator[sqlite3.Connection]:
    """Read saved evidence without migration, retirement or any other write."""
    path = Path(request.app.state.database_path).resolve()
    database = sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, check_same_thread=False, timeout=10)
    with closing(database) as connection:
        connection.row_factory = sqlite3.Row
        connection.execute('PRAGMA foreign_keys=ON')
        connection.execute('PRAGMA query_only=ON')
        yield connection


def get_write_database(request: Request) -> Iterator[sqlite3.Connection]:
    """Allow an explicit business transaction without unrelated maintenance writes."""
    yield from get_database(request)
