"""Frozen request receipts shared by all resident and optional commands."""

import hashlib
import json
import sqlite3
from typing import Any


class IdempotencyConflictError(RuntimeError):
    """The same request key was reused with different input."""



def _payload_hash(payload: dict[str, Any]) -> str:
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode()
    return hashlib.sha256(raw).hexdigest()



def _load_idempotent(
    connection: sqlite3.Connection,
    request_key: str,
    operation: str,
    payload: dict[str, Any],
) -> dict[str, Any] | None:
    row = connection.execute(
        "SELECT operation, payload_hash, result_json FROM idempotency_record WHERE request_key=?",
        (request_key,),
    ).fetchone()
    if row is None:
        return None
    if row["operation"] != operation or row["payload_hash"] != _payload_hash(payload):
        raise IdempotencyConflictError("request key was reused with different input")
    return json.loads(row["result_json"])



def _save_idempotent(
    connection: sqlite3.Connection,
    request_key: str,
    operation: str,
    payload: dict[str, Any],
    result: dict[str, Any],
    now: str,
) -> None:
    connection.execute(
        "INSERT INTO idempotency_record VALUES (?, ?, ?, ?, ?)",
        (request_key, operation, _payload_hash(payload), json.dumps(result), now),
    )
