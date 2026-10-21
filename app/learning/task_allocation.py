"""Resident task allocation and empty plans shared by independent workflows."""
import json
import sqlite3
from datetime import date, datetime
from typing import Any

from app.config import local_timezone_name
from app.core.idempotency import _load_idempotent, _save_idempotent
from app.learning.theory_scope import resolve_scope
from app.storage.ids import new_id
from app.storage.transactions import atomic, transaction


@atomic
def add_tasks(
    connection: sqlite3.Connection,
    plan_id: str,
    question_ids: list[str],
    origin: str,
    request_key: str,
    version_ids: dict[str, str] | None = None,
) -> dict[str, Any]:
    payload = {"plan_id": plan_id, "question_ids": question_ids, "origin": origin,
               "version_ids": version_ids or {}}
    existing = _load_idempotent(connection, request_key, "add_tasks", payload)
    if existing is not None:
        return existing
    now = datetime.now().astimezone().isoformat()
    created: list[str] = []
    with transaction(connection):
        for question_id in question_ids:
            version = connection.execute(
                "SELECT current_version_id FROM question WHERE id=?",
                (question_id,),
            ).fetchone()
            if version is None or version["current_version_id"] is None:
                continue
            version_id = (version_ids or {}).get(question_id, version["current_version_id"])
            chosen = connection.execute(
                "SELECT id,material_status FROM question_version WHERE id=? AND question_id=?",
                (version_id, question_id),
            ).fetchone()
            if chosen is None or chosen["material_status"] not in {"complete", "verified", "text_complete"}:
                continue
            pending = connection.execute(
                "SELECT id FROM task WHERE plan_id=? AND question_id=? "
                "AND status IN ('pending', 'in_progress')",
                (plan_id, question_id),
            ).fetchone()
            if pending is not None:
                continue
            task_id = new_id("task")
            connection.execute(
                "INSERT INTO task VALUES (?, ?, ?, ?, ?, 'added', 'pending', ?, NULL, NULL, NULL)",
                (task_id, plan_id, question_id, version_id, origin, now),
            )
            created.append(task_id)
        connection.execute(
            "UPDATE daily_plan SET added_target=added_target+? WHERE id=?",
            (len(created), plan_id),
        )
        result = {"plan_id": plan_id, "created_task_ids": created, "added": len(created)}
        _save_idempotent(connection, request_key, "add_tasks", payload, result, now)
    return result



def _plan_result(connection: sqlite3.Connection, plan_id: str) -> dict[str, Any]:
    rows = connection.execute(
        "SELECT id, question_id, question_version_id, status, target_kind FROM task "
        "WHERE plan_id=? AND status!='cancelled' ORDER BY created_at, id",
        (plan_id,),
    ).fetchall()
    plan = connection.execute("SELECT * FROM daily_plan WHERE id=?", (plan_id,)).fetchone()
    counts = dict(connection.execute("SELECT q.question_type,COUNT(*) FROM task t JOIN question q "
                                     "ON q.id=t.question_id WHERE t.plan_id=? AND t.target_kind='base' AND t.status!='cancelled' "
                                     "GROUP BY q.question_type", (plan_id,)).fetchall())
    shortages = {key: plan[field] - counts.get(kind, 0)
                 for key, field, kind in (("code", "code_target", "code"), ("unallocated", "theory_target", "theory"))
                 if plan[field] > counts.get(kind, 0)}
    return {"plan_id": plan_id, "tasks": [dict(row) for row in rows], "shortages": shortages}



@atomic
def ensure_daily_plan(connection, plan_date: date, request_key):
    row = connection.execute('SELECT id FROM daily_plan WHERE plan_date=?', (plan_date.isoformat(),)).fetchone()
    if row:
        return {'plan_id': row['id']}
    key = f'{request_key}:plan:{plan_date.isoformat()}'
    payload = {'date': plan_date.isoformat(), 'code_target': 0, 'theory_target': 0, 'module_quotas': {}}
    plan_id, now = new_id('plan'), datetime.now().astimezone().isoformat()
    scope = resolve_scope(connection, None, None, 0)
    connection.execute('INSERT INTO daily_plan(id,plan_date,timezone,code_target,theory_target,added_target,'
                       'allocation_json,created_at,theory_scope_json) VALUES (?,?,?,0,0,0,?,?,?)',
                       (plan_id, plan_date.isoformat(), local_timezone_name(), '{}', now,
                        json.dumps(scope, ensure_ascii=False, sort_keys=True)))
    result = _plan_result(connection, plan_id)
    _save_idempotent(connection, key, 'create_daily_plan', payload, result, now)
    return result
