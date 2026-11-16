"""Finalize one guided snapshot and reuse the original learning submission transaction."""
import hashlib
import json
from datetime import UTC, datetime

from app.core.idempotency import _load_idempotent, _save_idempotent
from app.domain import Submission
from app.learning.practice import PracticeError, submit_theory, submit_unable
from app.learning.theory_attempt_binding import GUIDED_SUBMISSION
from app.learning.theory_design_progress import load_guided_attempt, validate_design_progress
from app.storage.transactions import atomic


def _internal_key(task_id, design_id, request_key):
    raw = json.dumps([task_id, design_id, request_key], separators=(',', ':')).encode()
    return 'guided-theory:' + hashlib.sha256(raw).hexdigest()


def _finalize(connection, row, progress, at, submission_key):
    answered = all(part.state == 'answered' for part in progress.answers)
    coverage = row['coverage_status'] if answered else 'partial'
    connection.execute(
        'UPDATE theory_attempt_state SET answers_json=?,draft_note=?,revision=revision+1,updated_at=?,'
        'finalized_at=?,submission_coverage=?,submission_key=? WHERE attempt_id=? AND revision=?',
        (json.dumps(progress.model_dump()['answers'], ensure_ascii=False), progress.note, at,
         at, coverage, submission_key, row['attempt_id'], row['revision']),
    )


@atomic
def submit_design_progress(connection, task_id, design_id, expected_revision, progress, request_key,
                           *, mastery_level=None, review_choice=None, expected_review_round_id=None):
    payload = {'task_id': task_id, 'design_id': design_id, 'expected_revision': expected_revision,
               'progress': progress, 'mastery_level': mastery_level, 'review_choice': review_choice,
               'expected_review_round_id': expected_review_round_id}
    previous = _load_idempotent(connection, request_key, 'theory_design_submit', payload)
    if previous:
        return previous
    row = load_guided_attempt(connection, task_id, design_id)
    parsed, formatted = validate_design_progress(row, expected_revision, progress, final=True)
    if mastery_level == 'proficient' and (
        row['coverage_status'] != 'full' or any(part.state == 'unable' for part in parsed.answers)
    ):
        raise PracticeError('覆盖整题且每个小问都已回答时可以选择熟练')
    if formatted is not None and (review_choice is not None or expected_review_round_id is not None):
        raise PracticeError('复习依据选择只适用于整题明确不会的提交')
    internal_key = _internal_key(task_id, design_id, request_key)
    now = datetime.now(UTC)
    _finalize(connection, row, parsed, now.isoformat(), internal_key)
    submission = Submission(task_id=task_id, request_key=internal_key, submitted_at=now, entry_mode=row['entry_mode'],
                            answer_text=formatted, note=parsed.note, mastery_level=mastery_level,
                            review_choice=review_choice, expected_review_round_id=expected_review_round_id)
    old_submit = submit_unable if formatted is None else submit_theory
    result = old_submit(connection, submission, _guided_proof=GUIDED_SUBMISSION)
    result = {**result, 'design_id': design_id, 'revision': expected_revision + 1}
    _save_idempotent(connection, request_key, 'theory_design_submit', payload, result, now.isoformat())
    return result
