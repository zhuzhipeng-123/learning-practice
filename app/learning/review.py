import json
import sqlite3
from datetime import UTC, datetime, timedelta

from app.storage.ids import new_id

REQUIRED_VALID_PASSES = 5
REQUIRED_SPAN_SECONDS = 604_800


class ReviewError(RuntimeError):
    """A requested review transition is not allowed."""


def get_active_round(connection: sqlite3.Connection, question_id: str) -> sqlite3.Row | None:
    return connection.execute(
        "SELECT * FROM review_round WHERE question_id=? AND status='active'",
        (question_id,),
    ).fetchone()


def enter_review(
    connection: sqlite3.Connection,
    question_id: str,
    basis_id: str,
    entered_by: str,
    happened_at: datetime,
) -> str:
    """Create one active round or reuse the matching active round."""
    active = get_active_round(connection, question_id)
    if active is not None:
        if active["review_basis_id"] == basis_id:
            return active["id"]
        _end_round(connection, active["id"], "version_replaced", happened_at)
    round_id = new_id("round")
    connection.execute(
        "INSERT INTO review_round VALUES (?, ?, ?, 'active', ?, ?, NULL, NULL)",
        (round_id, question_id, basis_id, entered_by, happened_at.isoformat()),
    )
    _record_event(connection, round_id, "entered", happened_at, entered_by)
    from app.learning.review_schedule import create_policy
    create_policy(connection, round_id, happened_at, defer=entered_by in {
        'initial_practice', 'code_cannot_solve', 'theory_explicit_unable', 'interview_code_cannot_solve'})
    return round_id


def enter_code_review(connection, question_id, basis_id, entered_by, happened_at):
    active = get_active_round(connection, question_id)
    current = connection.execute('SELECT v.review_basis_id FROM question q JOIN question_version v '
                                 'ON v.id=q.current_version_id WHERE q.id=?', (question_id,)).fetchone()
    if active and active['review_basis_id'] != basis_id and current[0] != basis_id:
        return None
    return enter_review(connection, question_id, basis_id, entered_by, happened_at)


def record_valid_pass(
    connection: sqlite3.Connection,
    attempt_id: str,
    passed: bool,
) -> bool:
    """Project one eligible attempt into its frozen review round."""
    attempt = connection.execute(
        "SELECT a.*, v.review_basis_id FROM attempt a "
        "JOIN question_version v ON v.id=a.question_version_id WHERE a.id=?",
        (attempt_id,),
    ).fetchone()
    if attempt is None or attempt["submitted_at"] is None:
        raise ReviewError("attempt has not been submitted")
    if not passed or attempt["review_round_id"] is None:
        _remove_pass(connection, attempt_id)
        return False
    if not independent_pass_eligible(connection, attempt):
        _remove_pass(connection, attempt_id)
        return False
    _upsert_daily_pass(connection, attempt['review_round_id'], attempt)
    return recompute_round(connection, attempt['review_round_id'])


def recompute_round(connection: sqlite3.Connection, round_id: str) -> bool:
    from app.learning.review_schedule import schedule_states
    state = schedule_states(connection, round_ids=[round_id]).get(round_id)
    if state is not None:
        return state['phase'] == 'maintenance'
    passes = connection.execute(
        "SELECT submitted_at FROM valid_review_pass WHERE review_round_id=? ORDER BY julianday(submitted_at)",
        (round_id,),
    ).fetchall()
    qualifies = _passes_qualify(passes)
    review_round = connection.execute(
        "SELECT status, end_reason, question_id FROM review_round WHERE id=?",
        (round_id,),
    ).fetchone()
    if review_round is None:
        raise ReviewError("review round was not found")
    if qualifies and review_round["status"] == "active":
        last = datetime.fromisoformat(passes[-1]["submitted_at"])
        _end_round(connection, round_id, "criteria_met", last)
        _record_event(connection, round_id, "criteria_met", last, str(len(passes)))
    elif not qualifies and review_round["end_reason"] == "criteria_met":
        happened_at = datetime.now().astimezone()
        active = get_active_round(connection, review_round["question_id"])
        if active is None:
            connection.execute(
                "UPDATE review_round SET status='active', ended_at=NULL, end_reason=NULL WHERE id=?",
                (round_id,),
            )
        else:
            connection.execute(
                "UPDATE review_round SET end_reason='criteria_revoked' WHERE id=?", (round_id,),
            )
        _record_event(connection, round_id, "criteria_revoked", happened_at, str(len(passes)))
    return qualifies


def _passes_qualify(passes: list[sqlite3.Row]) -> bool:
    if len(passes) < REQUIRED_VALID_PASSES:
        return False
    first = datetime.fromisoformat(passes[0]["submitted_at"])
    last = datetime.fromisoformat(passes[-1]["submitted_at"])
    return (last - first).total_seconds() > REQUIRED_SPAN_SECONDS


def review_instant(value):
    """Parse retained timestamps exactly; invalid records remain diagnostic."""
    try:
        result = datetime.fromisoformat(value)
        return (result if result.tzinfo else result.replace(tzinfo=UTC)).astimezone(UTC)
    except (TypeError, ValueError):
        return None


def exposure_times(connection, question_ids=None):
    """All three learning exposure channels, with no body or answer reads."""
    selected = '(SELECT id FROM question)' if question_ids is None else '(SELECT value FROM json_each(?))'
    params = () if question_ids is None else (json.dumps(sorted(set(question_ids))),)*3
    rows = connection.execute(
        'SELECT question_id,NULL attempt_id,happened_at FROM question_exposure '
        f'WHERE question_id IN {selected} UNION ALL '
        'SELECT t.question_id,a.id,a.answer_exposed_at FROM attempt a JOIN task t ON t.id=a.task_id '
        f'WHERE a.answer_exposed_at IS NOT NULL AND t.question_id IN {selected} UNION ALL '
        'SELECT t.question_id,a.id,e.happened_at FROM answer_exposure e JOIN attempt a ON a.id=e.attempt_id '
        f'JOIN task t ON t.id=a.task_id WHERE t.question_id IN {selected}', params)
    result = {}
    for row in rows:
        result.setdefault(row['question_id'], []).append((row['attempt_id'], review_instant(row['happened_at'])))
    return result


def independent_pass_facts(connection, attempts):
    """Batch the same qualification inputs for writes and read-only suggestions."""
    ids = json.dumps([attempt['id'] for attempt in attempts])
    facts = {row['id']: dict(row) for row in connection.execute(
        'SELECT a.id,t.question_id,v.review_basis_id,r.review_basis_id round_basis_id,'
        "(a.code_self_result IS NOT NULL OR COALESCE(rv.verified,q.source_kind='feishu') OR EXISTS("
        "SELECT 1 FROM evaluation e WHERE e.attempt_id=a.id AND e.adopted=1 AND e.corrected_by_user=1 "
        "AND e.verdict='aligned')) assessment_eligible "
        'FROM attempt a JOIN task t ON t.id=a.task_id JOIN question_version v ON v.id=a.question_version_id '
        'JOIN question q ON q.id=v.question_id LEFT JOIN review_round r ON r.id=a.review_round_id '
        'LEFT JOIN reference_verification rv ON rv.version_id=v.id '
        'WHERE a.id IN (SELECT value FROM json_each(?))', (ids,))}
    return facts, exposure_times(connection, [row['question_id'] for row in facts.values()])


def independent_pass_eligible(connection, attempt, *, facts=None):
    """Qualification only: the caller separately supplies a successful adopted outcome."""
    records, exposures = facts if facts is not None else independent_pass_facts(connection, [attempt])
    fact = records.get(attempt['id'])
    submitted = review_instant(attempt['submitted_at'])
    if not submitted or not fact or not fact['assessment_eligible'] or not fact['round_basis_id']:
        return False
    if fact['review_basis_id'] != fact['round_basis_id']:
        return False
    own_exposure = review_instant(attempt['answer_exposed_at'])
    if attempt['answer_exposed_at'] is not None and own_exposure is None:
        return False
    if own_exposure is not None and own_exposure <= submitted:
        return False
    return not any(instant is not None and submitted-timedelta(hours=24) < instant <= submitted
                   for owner, instant in exposures.get(fact['question_id'], []) if owner != attempt['id'])


def exposed_recently(
    connection: sqlite3.Connection,
    question_id: str,
    at: datetime,
    exclude_attempt_id: str | None = None,
) -> bool:
    at = at.astimezone(UTC)
    return any(instant is not None and at-timedelta(hours=24) < instant <= at
               for owner, instant in exposure_times(connection, [question_id]).get(question_id, [])
               if exclude_attempt_id is None or owner != exclude_attempt_id)


def review_hint_flags(connection: sqlite3.Connection, at: datetime):
    """Load exact per-round hint inputs in fixed queries instead of per-row reads."""
    instant = at.astimezone(UTC)
    cutoff = instant - timedelta(hours=24)
    today_passes = {row['review_round_id'] for row in connection.execute(
        'SELECT DISTINCT review_round_id FROM valid_review_pass WHERE activity_date=?',
        (at.date().isoformat(),))}
    exposed_questions = {question for question, records in exposure_times(connection).items()
                         if any(stamp is not None and cutoff < stamp <= instant for _, stamp in records)}
    return today_passes, exposed_questions


def _upsert_daily_pass(
    connection: sqlite3.Connection,
    round_id: str,
    attempt: sqlite3.Row,
) -> None:
    existing = connection.execute(
        "SELECT id, submitted_at FROM valid_review_pass "
        "WHERE review_round_id=? AND activity_date=?",
        (round_id, attempt["activity_date"]),
    ).fetchone()
    if existing is not None and datetime.fromisoformat(existing["submitted_at"]) <= datetime.fromisoformat(attempt["submitted_at"]):
        return
    if existing is not None:
        connection.execute("DELETE FROM valid_review_pass WHERE id=?", (existing["id"],))
    connection.execute(
        "INSERT INTO valid_review_pass VALUES (?, ?, ?, ?, ?)",
        (
            new_id("pass"),
            round_id,
            attempt["id"],
            attempt["activity_date"],
            attempt["submitted_at"],
        ),
    )


def _remove_pass(connection: sqlite3.Connection, attempt_id: str) -> None:
    removed = connection.execute(
        "SELECT review_round_id,activity_date FROM valid_review_pass WHERE attempt_id=?",
        (attempt_id,),
    ).fetchone()
    connection.execute("DELETE FROM valid_review_pass WHERE attempt_id=?", (attempt_id,))
    if removed is None:
        return
    # A corrected assessment may uncover another valid answer on the same local day.
    candidates = connection.execute(
        "SELECT DISTINCT a.*,a.rowid attempt_rowid FROM attempt a LEFT JOIN evaluation e ON e.attempt_id=a.id "
        "AND e.adopted=1 WHERE a.review_round_id=? AND a.activity_date=? AND a.id!=? "
        "AND a.submitted_at IS NOT NULL "
        "AND EXISTS (SELECT 1 FROM question_version v JOIN review_round r ON r.id=a.review_round_id "
        "WHERE v.id=a.question_version_id AND v.review_basis_id=r.review_basis_id) "
        "AND (a.code_self_result='can_solve' OR (e.status='complete' AND e.verdict='aligned'))",
        (removed["review_round_id"], removed["activity_date"], attempt_id),
    ).fetchall()
    candidates = sorted((row for row in candidates if review_instant(row['submitted_at']) is not None),
                        key=lambda row: (review_instant(row['submitted_at']),row['attempt_rowid']))
    facts = independent_pass_facts(connection, candidates)
    for candidate in candidates:
        if independent_pass_eligible(connection, candidate, facts=facts):
            _upsert_daily_pass(connection, removed["review_round_id"], candidate)
            break
    recompute_round(connection, removed["review_round_id"])


def _end_round(
    connection: sqlite3.Connection,
    round_id: str,
    reason: str,
    happened_at: datetime,
) -> None:
    connection.execute(
        "UPDATE review_round SET status='ended', ended_at=?, end_reason=? WHERE id=?",
        (happened_at.isoformat(), reason, round_id),
    )


def _record_event(
    connection: sqlite3.Connection,
    round_id: str,
    event_type: str,
    happened_at: datetime,
    detail: str,
) -> None:
    connection.execute(
        "INSERT INTO review_event VALUES (?, ?, ?, ?, ?)",
        (
            new_id("event"),
            round_id,
            event_type,
            happened_at.isoformat(),
            json.dumps({"detail": detail}, ensure_ascii=False),
        ),
    )
