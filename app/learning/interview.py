import sqlite3
from datetime import UTC, datetime

from app.core.idempotency import _load_idempotent, _save_idempotent
from app.learning.learning_clock import local_date
from app.learning.practice import add_question_to_review
from app.learning.reflections import mark_model_reflections_stale
from app.learning.review import enter_review, get_active_round
from app.storage.ids import new_id
from app.storage.transactions import atomic, transaction


class InterviewError(RuntimeError):
    """An interview session transition is invalid."""


def _has_unsubmitted_attempt(connection, task_id):
    # Retired drafts remain evidence, but cannot be submitted through practice.
    return connection.execute(
        "SELECT 1 FROM attempt a JOIN task t ON t.id=a.task_id "
        "WHERE a.task_id=? AND a.submitted_at IS NULL "
        "AND t.status IN ('pending','in_progress') LIMIT 1",
        (task_id,),
    ).fetchone() is not None


@atomic
def start_session(
    connection: sqlite3.Connection,
    task_id: str,
    created_at: datetime,
) -> str:
    existing = connection.execute("SELECT id FROM interview_session WHERE task_id=? AND status='active'", (task_id,)).fetchone()
    if existing:
        return existing["id"]
    task = connection.execute(
        "SELECT question_id,question_version_id,status FROM task WHERE id=?",
        (task_id,),
    ).fetchone()
    if task is None:
        raise InterviewError("task was not found")
    if task["status"] in {"completed", "cancelled"}:
        raise InterviewError("请选择未完成的任务，或创建一次新的复习任务")
    if connection.execute(
        "SELECT 1 FROM interview_session s JOIN task t ON t.id=s.task_id "
        "WHERE t.question_id=? AND s.status='active' LIMIT 1", (task['question_id'],),
    ).fetchone():
        raise InterviewError('这题有正在进行的面试，请先完成原会话；刷新复习页可继续已有面试')
    if _has_unsubmitted_attempt(connection, task_id):
        raise InterviewError('这题有未提交的练习答文，请先返回原练习完成作答，再开始面试')
    session_id = new_id("interview")
    connection.execute(
        "INSERT INTO interview_session VALUES (?, ?, ?, 'active', ?, NULL)",
        (session_id, task_id, task["question_version_id"], created_at.astimezone(UTC).isoformat()),
    )
    return session_id


@atomic
def add_turn(
    connection: sqlite3.Connection,
    session_id: str,
    role: str,
    content: str,
    created_at: datetime,
    request_key: str | None = None,
    expected_revision: str | None = None,
) -> str:
    payload = {"session_id": session_id, "role": role, "content": content}
    if expected_revision is not None:
        payload['expected_revision'] = expected_revision
    if request_key:
        existing = _load_idempotent(connection, request_key, "interview_turn", payload)
        if existing:
            return existing["turn_id"]
    if role not in {"user", "assistant"} or not content.strip() or len(content) > 30000:
        raise ValueError("a valid interview turn is required")
    session = connection.execute(
        "SELECT status,task_id FROM interview_session WHERE id=?",
        (session_id,),
    ).fetchone()
    if session is None or session["status"] != "active":
        raise InterviewError("interview session is not active")
    if role == 'user' and _has_unsubmitted_attempt(connection, session['task_id']):
        raise InterviewError('这题有未提交的练习答文，请先返回原练习完成作答，再继续面试')
    if expected_revision is not None and conversation_revision(connection, session_id) != expected_revision:
        raise InterviewError('对话已更新，请先刷新对话，再确认这段回答对应的问题；草稿仍保留')
    turn_id = new_id("turn")
    with transaction(connection):
        connection.execute(
            "INSERT INTO interview_turn VALUES (?, ?, ?, ?, ?)",
            (turn_id, session_id, role, content, created_at.astimezone(UTC).isoformat()),
        )
        mark_model_reflections_stale(connection, local_date(created_at))
        if role == "user":
            connection.execute(
                "UPDATE task SET status='completed', completed_at=COALESCE(completed_at, ?) "
                "WHERE id=(SELECT task_id FROM interview_session WHERE id=?) AND status!='cancelled'",
                (created_at.astimezone(UTC).isoformat(), session_id),
            )
            connection.execute("UPDATE question SET first_submitted_at=COALESCE(first_submitted_at,?) "
                               "WHERE id=(SELECT t.question_id FROM task t JOIN interview_session s "
                               "ON s.task_id=t.id WHERE s.id=?)", (created_at.astimezone(UTC).isoformat(), session_id))
            context = connection.execute(
                'SELECT t.question_id,v.review_basis_id FROM interview_session s JOIN task t ON t.id=s.task_id '
                'JOIN question_version v ON v.id=s.question_version_id WHERE s.id=?', (session_id,),
            ).fetchone()
            if get_active_round(connection, context['question_id']) is None:
                enter_review(connection, context['question_id'], context['review_basis_id'],
                             'initial_practice', created_at.astimezone(UTC))
        if request_key:
            _save_idempotent(connection, request_key, "interview_turn", payload, {"turn_id": turn_id}, created_at.astimezone(UTC).isoformat())
    return turn_id


@atomic
def end_session(connection: sqlite3.Connection, session_id: str, ended_at: datetime) -> None:
    connection.execute(
        "UPDATE interview_session SET status='ended', ended_at=? WHERE id=?",
        (ended_at.astimezone(UTC).isoformat(), session_id),
    )


@atomic
def create_derived_theory_question(
    connection: sqlite3.Connection,
    session_id: str,
    prompt: str,
    reference_text: str,
    category_path: str,
    confirmed_by_user: bool,
    created_at: datetime,
    turn_id: str | None = None,
    request_key: str | None = None,
    reference_verified: bool = False,
) -> str:
    """Create a traceable derived question only after explicit confirmation."""
    if not confirmed_by_user:
        raise InterviewError("derived theory questions require explicit confirmation")
    if not prompt.strip() or not reference_text.strip():
        raise InterviewError("derived question requires standalone prompt and reference")
    payload = {'session_id': session_id, 'turn_id': turn_id, 'prompt': prompt,
               'reference_text': reference_text, 'category_path': category_path,
               'reference_verified': reference_verified}
    if request_key:
        previous = _load_idempotent(connection, request_key, 'interview_derived', payload)
        if previous:
            connection.execute('INSERT OR IGNORE INTO question_exposure VALUES (?,?)',
                               (previous['question_id'], created_at.astimezone(UTC).isoformat()))
            return previous['question_id']
    session = connection.execute(
        "SELECT s.question_version_id,t.question_id FROM interview_session s JOIN task t ON t.id=s.task_id WHERE s.id=?",
        (session_id,),
    ).fetchone()
    if session is None:
        raise InterviewError("interview session was not found")
    if turn_id:
        turn = connection.execute(
            "SELECT id FROM interview_turn WHERE id=? AND session_id=? AND role='assistant' "
            "AND NOT EXISTS(SELECT 1 FROM model_job j WHERE j.result_id=interview_turn.id AND j.purpose='interview_feedback')",
            (turn_id, session_id),
        ).fetchone()
        if not turn:
            raise InterviewError('请选择本场面试的一条追问')
        existing = connection.execute('SELECT question_id FROM interview_derivation WHERE session_id=? AND turn_id=?',
                                      (session_id, turn_id)).fetchone()
        if existing:
            return _existing_derivation(connection, existing['question_id'], payload, request_key, created_at)
    else:
        existing = connection.execute(
            'SELECT d.question_id FROM interview_derivation d JOIN question_version v ON v.question_id=d.question_id '
            'WHERE d.session_id=? AND d.turn_id IS NULL AND v.prompt=?', (session_id, prompt),
        ).fetchone()
        if existing:
            return _existing_derivation(connection, existing['question_id'], payload, request_key, created_at)
    question_id = new_id("question")
    basis_id = new_id("basis")
    version_id = new_id("version")
    now = created_at.astimezone(UTC).isoformat()
    with transaction(connection):
        connection.execute(
            "INSERT INTO question(id, question_type, source_kind, created_at) "
            "VALUES (?, 'theory', 'derived', ?)",
            (question_id, now),
        )
        connection.execute(
            "INSERT INTO review_basis VALUES (?, ?, ?, ?)",
            (basis_id, question_id, f"derived:{session_id}:{prompt}", now),
        )
        connection.execute(
            "INSERT INTO question_version VALUES (?, ?, NULL, ?, ?, ?, ?, 'text_complete', ?, ?, ?)",
            (
                version_id,
                question_id,
                basis_id,
                prompt,
                reference_text,
                category_path,
                f"derived:{session_id}:{prompt}:{reference_text}",
                f"derived from interview session {session_id}",
                now,
            ),
        )
        connection.execute(
            "UPDATE question SET current_version_id=? WHERE id=?",
            (version_id, question_id),
        )
        add_question_to_review(connection, question_id, f"interview:{session_id}", created_at)
        connection.execute('INSERT INTO interview_derivation VALUES (?,?,?,?,?)',
                           (question_id, session['question_id'], session_id, turn_id, int(reference_verified)))
        from app.learning.reference_state import save_verification
        save_verification(connection, version_id, reference_verified, now)
        connection.execute('INSERT OR IGNORE INTO question_exposure VALUES (?,?)', (question_id, now))
        if request_key:
            _save_idempotent(connection, request_key, 'interview_derived', payload,
                             {'question_id': question_id, 'version_id': version_id}, now)
    return question_id


def _existing_derivation(connection, question_id, payload, request_key, created_at):
    from app.learning.reference_state import verification
    row = connection.execute('SELECT v.* FROM question q JOIN question_version v ON v.id=q.current_version_id WHERE q.id=?', (question_id,)).fetchone()
    if any(payload[key] != row[key] for key in ('prompt', 'reference_text', 'category_path')) or payload['reference_verified'] != verification(connection, row['id'])['verified']:
        raise InterviewError('这条追问已有复习题，请重新打开编辑器后保存新版本；本次修改没有被保存')
    if request_key:
        _save_idempotent(connection, request_key, 'interview_derived', payload, {'question_id': question_id, 'version_id': row['id']}, created_at.isoformat())
    connection.execute('INSERT OR IGNORE INTO question_exposure VALUES (?,?)', (question_id, created_at.astimezone(UTC).isoformat()))
    return question_id


def conversation_revision(connection, session_id):
    row = connection.execute("SELECT t.id FROM interview_turn t WHERE t.session_id=? AND NOT EXISTS "
        "(SELECT 1 FROM model_job j WHERE j.result_id=t.id AND j.purpose='interview_feedback') ORDER BY t.rowid DESC LIMIT 1",
        (session_id,)).fetchone()
    return row[0] if row else ''
