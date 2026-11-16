"""Shared HTTP annotations; storage dependencies retain their callable identities."""

import sqlite3
from typing import Annotated

from fastapi import Depends, Header

from app.storage.dependencies import get_database, get_readonly_database, get_write_database

Database = Annotated[sqlite3.Connection, Depends(get_database)]
ReadDatabase = Annotated[sqlite3.Connection, Depends(get_readonly_database)]
WriteDatabase = Annotated[sqlite3.Connection, Depends(get_write_database)]

RequestKey = Annotated[str, Header(alias='Idempotency-Key')]
BoundedRequestKey = Annotated[str, Header(alias='Idempotency-Key', min_length=1, max_length=200)]
# Keep = None on optional endpoint parameters; Annotated must not supply the default.
OptionalRequestKey = Annotated[str | None, Header(alias='Idempotency-Key')]
