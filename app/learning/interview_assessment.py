"""Record the user's code self-assessment without treating chat as an independent pass."""

from datetime import UTC, datetime

from app.core.idempotency import _load_idempotent, _save_idempotent
from app.domain import Submission
from app.learning.interview import InterviewError
from app.learning.learning_clock import local_date
from app.learning.practice import _complete_attempt
from app.learning.review import enter_code_review
from app.storage.ids import new_id
from app.storage.transactions import atomic


@atomic
def assess_code(connection, session_id, result, note, request_key):
    if result not in {'can_solve', 'cannot_solve'}:
        raise InterviewError('请选择会做或不会做')
    payload = {'session_id': session_id, 'result': result, 'note': note}
    saved = _load_idempotent(connection, request_key, 'interview_assessment', payload)
    if saved:
        return saved
    session = connection.execute(
        "SELECT s.task_id,s.question_version_id,t.question_id,v.review_basis_id FROM interview_session s "
        "JOIN task t ON t.id=s.task_id JOIN question q ON q.id=t.question_id "
        "JOIN question_version v ON v.id=s.question_version_id WHERE s.id=? AND q.question_type='code' "
        "AND EXISTS(SELECT 1 FROM interview_turn it WHERE it.session_id=s.id AND it.role='user')", (session_id,),
    ).fetchone()
    if not session:
        raise InterviewError('先保存这道代码题的回答，再记录自评')
    if connection.execute('SELECT 1 FROM attempt WHERE task_id=? AND submitted_at IS NOT NULL', (session['task_id'],)).fetchone():
        raise InterviewError('这道主问题已有自评记录，请到作答历史查看')
    now = datetime.now(UTC)
    # Submit a separate assessment directly, preserving any retired practice
    # draft and the one-active-attempt index. Shared completion bookkeeping follows.
    attempt_id = new_id('attempt')
    connection.execute(
        'INSERT INTO attempt(id,task_id,question_version_id,entry_mode,started_at,'
        'submitted_at,activity_date,code_self_result,note) VALUES (?,?,?,?,?,?,?,?,?)',
        (attempt_id, session['task_id'], session['question_version_id'], 'interview',
         now.isoformat(), now.isoformat(), local_date(now).isoformat(), result, note),
    )
    _complete_attempt(connection, attempt_id, Submission(session['task_id'], request_key, now, 'interview', code_self_result=result, note=note),
                      now, local_date(now).isoformat())
    round_id = None
    if result == 'cannot_solve':
        round_id = enter_code_review(connection, session['question_id'], session['review_basis_id'], 'interview_code_cannot_solve', now)
        connection.execute('UPDATE attempt SET review_round_id=? WHERE id=?', (round_id, attempt_id))
    response = {'attempt_id': attempt_id, 'result': result, 'counted_as_review_pass': False,
                'review_basis_conflict': result == 'cannot_solve' and round_id is None}
    _save_idempotent(connection, request_key, 'interview_assessment', payload, response, now.isoformat())
    return response
