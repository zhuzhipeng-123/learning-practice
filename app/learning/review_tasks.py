import sqlite3
from datetime import UTC, date, datetime

from app.core.idempotency import _load_idempotent, _save_idempotent
from app.learning.task_allocation import add_tasks, ensure_daily_plan
from app.storage.transactions import atomic


@atomic
def start_review_task(
    connection: sqlite3.Connection,
    question_id: str,
    plan_date: date,
    request_key: str,
) -> dict[str, object]:
    """Reuse a compatible pending task or append one review task for today."""
    payload = {"question_id": question_id, "plan_date": plan_date.isoformat()}
    existing = _load_idempotent(connection, request_key, "start_review", payload)
    if existing is not None:
        return existing
    if connection.execute(
        "SELECT 1 FROM interview_session s JOIN task t ON t.id=s.task_id "
        "WHERE t.question_id=? AND s.status='active' LIMIT 1", (question_id,),
    ).fetchone():
        raise ValueError('这题有正在进行的面试，请先完成面试；刷新复习页可继续已有会话')
    active = connection.execute(
        "SELECT r.review_basis_id FROM review_round r WHERE r.question_id=? AND r.status='active'",
        (question_id,),
    ).fetchone()
    if active is None:
        raise ValueError("question has no active review round")
    pending = connection.execute(
        "SELECT t.id FROM task t JOIN question_version v ON v.id=t.question_version_id "
        "JOIN daily_plan p ON p.id=t.plan_id "
        "WHERE t.question_id=? AND t.status IN ('pending', 'in_progress') "
        "AND v.review_basis_id=? AND p.plan_date<=? ORDER BY t.created_at LIMIT 1",
        (question_id, active["review_basis_id"], plan_date.isoformat()),
    ).fetchone()
    if pending is not None:
        result = {"task_id": pending["id"], "created": False}
        _save_idempotent(connection, request_key, "start_review", payload, result, datetime.now(UTC).isoformat())
        return result
    conflict = connection.execute(
        "SELECT t.id FROM task t JOIN daily_plan p ON p.id=t.plan_id "
        "WHERE t.question_id=? AND t.status IN ('pending','in_progress') "
        "AND p.plan_date<=? "
        "ORDER BY t.created_at LIMIT 1", (question_id, plan_date.isoformat()),
    ).fetchone()
    if conflict:
        result = {'task_id': conflict['id'], 'created': False, 'version_conflict': True,
                  'message': '这题已有另一版本的练习，请先继续该任务；本次不会计入旧版本复习。完成后可再练旧版本。'}
        _save_idempotent(connection, request_key, 'start_review', payload, result, datetime.now(UTC).isoformat())
        return result
    version = connection.execute(
        "SELECT id FROM question_version WHERE question_id=? AND review_basis_id=? ORDER BY rowid DESC LIMIT 1",
        (question_id, active["review_basis_id"]),
    ).fetchone()
    plan = ensure_daily_plan(connection, plan_date, request_key)
    result = add_tasks(
        connection,
        plan["plan_id"],
        [question_id],
        "review",
        f"{request_key}:task",
        version_ids={question_id: version["id"]},
    )
    if not result["created_task_ids"]:
        raise ValueError("review task could not be created")
    response = {"task_id": result["created_task_ids"][0], "created": True}
    _save_idempotent(connection, request_key, "start_review", payload, response, datetime.now(UTC).isoformat())
    return response
