"""Retirement is resident learning protection, independent of entry pages."""

from datetime import UTC, datetime


def retire_tasks(connection, task_ids, *, end_interviews=True):
    for task_id in task_ids:
        connection.execute("UPDATE task SET status='cancelled' WHERE id=? AND status IN ('pending','in_progress')", (task_id,))
        if end_interviews:
            connection.execute("UPDATE interview_session SET status='ended',ended_at=? WHERE task_id=? AND status='active' "
                               "AND EXISTS(SELECT 1 FROM task WHERE id=? AND status='cancelled')",
                               (datetime.now(UTC).isoformat(), task_id, task_id))
