import sqlite3
from datetime import UTC, date, datetime, timedelta

import pytest

from app.core.idempotency import IdempotencyConflictError
from app.domain import Submission
from app.learning.practice import (
    add_question_to_review,
    start_attempt,
    submit_code,
    submit_theory,
)
from app.learning.review import record_valid_pass
from app.plugins.today.tasks import create_daily_plan
from tests.learning_fixtures import make_plan, seed_question


def test_daily_plan_is_stable_and_idempotent(database: sqlite3.Connection) -> None:
    seed_question(database, "code")

    first = create_daily_plan(database, date(2026, 9, 11), 1, 0, {}, "same-key", 1)
    second = create_daily_plan(database, date(2026, 9, 11), 1, 0, {}, "same-key", 99)

    assert first == second
    assert database.execute("SELECT COUNT(*) FROM task").fetchone()[0] == 1


def test_idempotency_key_rejects_changed_payload(database: sqlite3.Connection) -> None:
    seed_question(database, "code")
    create_daily_plan(database, date(2026, 9, 11), 1, 0, {}, "same-key", 1)

    with pytest.raises(IdempotencyConflictError):
        create_daily_plan(database, date(2026, 9, 11), 0, 1, {}, "same-key", 1)


def test_code_cannot_solve_completes_and_enters_review(
    database: sqlite3.Connection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seed_question(database, "code")
    task = make_plan(database, "code")
    now = datetime(2026, 9, 11, 8, tzinfo=UTC)
    start_attempt(database, task["id"], "daily", now)
    submission = Submission(
        task_id=task["id"],
        request_key="submit-code",
        submitted_at=now,
        entry_mode="daily",
        code_self_result="cannot_solve",
    )

    first = submit_code(database, submission)
    second = submit_code(database, submission)

    assert first == second
    assert first["task_completed"] is True
    assert first["passed"] is False
    assert first["review_round_id"] is not None
    assert database.execute("SELECT status FROM task").fetchone()[0] == "completed"


def test_theory_submission_enters_consolidation_without_retroactive_credit(
    database: sqlite3.Connection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    question_id = seed_question(database, "theory")
    task = make_plan(database, "theory")
    now = datetime(2026, 9, 11, 8, tzinfo=UTC)
    start_attempt(database, task["id"], "daily", now)

    result = submit_theory(
        database,
        Submission(
            task_id=task["id"],
            request_key="submit-theory",
            submitted_at=now,
            entry_mode="daily",
            answer_text="my answer",
        ),
    )

    assert result["evaluation_status"] == "pending"
    assert result["review_membership_changed"] is True
    assert database.execute("SELECT answer_text FROM attempt").fetchone()[0] == "my answer"
    assert database.execute("SELECT COUNT(*) FROM review_round").fetchone()[0] == 1
    assert database.execute("SELECT review_round_id FROM attempt").fetchone()[0] is None
    assert database.execute("SELECT COUNT(*) FROM valid_review_pass").fetchone()[0] == 0
    add_question_to_review(database, question_id, "explicit_click", now)
    assert database.execute("SELECT COUNT(*) FROM review_round").fetchone()[0] == 1


def test_legacy_review_requires_five_passes_and_strictly_more_than_seven_days(
    database: sqlite3.Connection,
) -> None:
    question_id = seed_question(database, "theory")
    basis_id = database.execute("SELECT review_basis_id FROM question_version").fetchone()[0]
    start = datetime(2026, 9, 1, 0, tzinfo=UTC)
    from tests.learning_fixtures import review
    round_id = review(database, question_id, start)
    from app.learning.task_allocation import add_tasks
    plan = create_daily_plan(database, date(2026, 9, 1), 0, 0, {}, "review-plan", 1)
    task_id = add_tasks(database, plan["plan_id"], [question_id], "review", "legacy-task")["created_task_ids"][0]
    task = database.execute("SELECT * FROM task WHERE id=?", (task_id,)).fetchone()

    offsets = [0, 1, 2, 3, 7]
    attempt_ids = []
    for index, days in enumerate(offsets):
        submitted = start + timedelta(days=days)
        attempt_id = f"attempt-{index}"
        attempt_ids.append(attempt_id)
        database.execute(
            "INSERT INTO attempt(id, task_id, question_version_id, review_round_id, entry_mode, "
            "started_at, submitted_at, activity_date, answer_text) VALUES (?, ?, ?, ?, 'review', ?, ?, ?, 'answer')",
            (
                attempt_id,
                task["id"],
                task["question_version_id"],
                round_id,
                submitted.isoformat(),
                submitted.isoformat(),
                submitted.astimezone().date().isoformat(),
            ),
        )
        record_valid_pass(database, attempt_id, True)
    assert database.execute("SELECT status FROM review_round").fetchone()[0] == "active"

    sixth = start + timedelta(days=7, seconds=1)
    database.execute(
        "INSERT INTO attempt(id, task_id, question_version_id, review_round_id, entry_mode, "
        "started_at, submitted_at, activity_date, answer_text) VALUES (?, ?, ?, ?, 'review', ?, ?, ?, 'answer')",
        (
            "attempt-sixth",
            task["id"],
            task["question_version_id"],
            round_id,
            sixth.isoformat(),
            sixth.isoformat(),
            "2026-09-09",
        ),
    )
    record_valid_pass(database, "attempt-sixth", True)

    review_round = database.execute("SELECT * FROM review_round").fetchone()
    assert review_round["status"] == "ended"
    assert review_round["end_reason"] == "criteria_met"
    assert (
        basis_id
        == database.execute(
            "SELECT review_basis_id FROM review_round WHERE id=?", (round_id,)
        ).fetchone()[0]
    )


def test_recent_answer_exposure_blocks_a_later_pass(database: sqlite3.Connection) -> None:
    question_id = seed_question(database, "theory")
    start = datetime(2026, 9, 1, 0, tzinfo=UTC)
    round_id = add_question_to_review(database, question_id, "explicit_click", start)
    plan = create_daily_plan(database, date(2026, 9, 1), 0, 1, {}, "exposure-plan", 1)
    task = plan["tasks"][0]
    database.execute(
        "INSERT INTO attempt(id, task_id, question_version_id, review_round_id, entry_mode, "
        "started_at, submitted_at, activity_date, answer_text, answer_exposed_at) "
        "VALUES ('exposed', ?, ?, ?, 'review', ?, ?, '2026-09-01', 'answer', ?)",
        (
            task["id"],
            task["question_version_id"],
            round_id,
            start.isoformat(),
            start.isoformat(),
            start.isoformat(),
        ),
    )
    later = start + timedelta(hours=23)
    database.execute(
        "INSERT INTO attempt(id, task_id, question_version_id, review_round_id, entry_mode, "
        "started_at, submitted_at, activity_date, answer_text) "
        "VALUES ('later', ?, ?, ?, 'review', ?, ?, '2026-09-01', 'answer')",
        (task["id"], task["question_version_id"], round_id, later.isoformat(), later.isoformat()),
    )

    record_valid_pass(database, "later", True)

    count = database.execute("SELECT COUNT(*) FROM valid_review_pass").fetchone()[0]
    assert count == 0
