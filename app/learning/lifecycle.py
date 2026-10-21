"""Retirement is resident learning protection, independent of entry pages."""

from datetime import UTC, datetime

from app.learning.learning_clock import local_today
from app.storage.transactions import atomic


def retire_tasks(connection, task_ids, *, end_interviews=True):
    for task_id in task_ids:
        connection.execute("UPDATE task SET status='cancelled' WHERE id=? AND status IN ('pending','in_progress')", (task_id,))
        if end_interviews:
            connection.execute("UPDATE interview_session SET status='ended',ended_at=? WHERE task_id=? AND status='active' "
                               "AND EXISTS(SELECT 1 FROM task WHERE id=? AND status='cancelled')",
                               (datetime.now(UTC).isoformat(), task_id, task_id))



@atomic
def retire_expired(connection):
    rows = connection.execute("SELECT t.id FROM task t JOIN daily_plan p ON p.id=t.plan_id "
        "WHERE t.origin IN ('daily','free_practice') AND t.status IN ('pending','in_progress') AND p.plan_date<?",
        (local_today().isoformat(),)).fetchall()
    retire_tasks(connection, [row[0] for row in rows], end_interviews=False)



def replace_free_tasks(connection, kind, keep_ids):
    rows = connection.execute("SELECT t.id FROM task t JOIN question q ON q.id=t.question_id "
        "WHERE t.origin='free_practice' AND q.question_type=? AND t.status IN ('pending','in_progress')", (kind,)).fetchall()
    retire_tasks(connection, [row[0] for row in rows if row[0] not in keep_ids])
