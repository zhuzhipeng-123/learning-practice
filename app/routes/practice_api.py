import json
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.core.idempotency import IdempotencyConflictError
from app.domain import MasteryLevel, Submission
from app.learning.practice import (
    add_question_to_review,
    expose_answer,
    set_mastery_level,
    start_attempt,
    submit_code,
    submit_theory,
    submit_unable,
)
from app.learning.theory_attempt_binding import TheoryBindingConflict
from app.learning.theory_design_evidence import GUIDED_RUBRIC, guided_evidence, guided_feedback
from app.routes.dependencies import Database, OptionalRequestKey, RequestKey, WriteDatabase
from app.storage.transactions import transaction

router = APIRouter(prefix="/api")


@router.post('/tasks/{task_id}/previous-note')
def previous_note(task_id: str, database: WriteDatabase):
    from app.learning.daily_context import read_previous_note
    try:
        return JSONResponse(read_previous_note(database, task_id), headers={'Cache-Control':'no-store'})
    except ValueError as error:
        raise HTTPException(404, str(error)) from error


class StartRequest(BaseModel):
    entry_mode: str
    started_at: datetime
    presentation: Literal['original', 'guided'] = 'original'
    design_id: str | None = Field(default=None, min_length=1, max_length=200)
    output_hash: str | None = Field(default=None, min_length=64, max_length=64)


class ExposureRequest(BaseModel):
    exposed_at: datetime
    include_saved: bool = False
    record_id: str | None = Field(default=None, max_length=200)


class CodeSubmissionRequest(BaseModel):
    submitted_at: datetime
    entry_mode: str
    code_self_result: Literal["can_solve", "cannot_solve"]
    answer_text: str | None = Field(default=None, max_length=30000)
    note: str | None = Field(default=None, max_length=20000)
    mastery_level: MasteryLevel | None = None
    review_choice: Literal['keep_existing', 'use_current'] | None = None
    expected_review_round_id: str | None = None


class TheorySubmissionRequest(BaseModel):
    submitted_at: datetime
    entry_mode: str
    answer_text: str = Field(min_length=1, max_length=30000)
    note: str | None = Field(default=None, max_length=20000)
    mastery_level: MasteryLevel | None = None


class UnableSubmissionRequest(BaseModel):
    submitted_at: datetime
    entry_mode: str
    mastery_level: MasteryLevel
    note: str | None = Field(default=None, max_length=20000)
    review_choice: Literal['keep_existing', 'use_current'] | None = None
    expected_review_round_id: str | None = None


class MasteryRequest(BaseModel):
    mastery_level: MasteryLevel
    expected_mastery_id: str | None


class ReviewRequest(BaseModel):
    entered_by: str
    happened_at: datetime
    task_id: str | None = None
    review_choice: Literal['keep_existing', 'use_current'] | None = None
    expected_review_round_id: str | None = None


class EvaluationCorrection(BaseModel):
    expected_adoption: str | None = None
    verdict: Literal["aligned", "needs_review", "unable_to_assess"]


@router.post("/tasks/{task_id}/attempts")
def start_task_attempt(
    task_id: str,
    body: StartRequest,
    database: Database,
):
    try:
        attempt_id = start_attempt(database, task_id, body.entry_mode, datetime.now(UTC),
                                   presentation=body.presentation, design_id=body.design_id, output_hash=body.output_hash)
    except TheoryBindingConflict as error:
        return JSONResponse(status_code=409, content={'detail': str(error), 'presentation': error.presentation,
                                                      'request_state': 'failed'})
    return {'attempt_id': attempt_id}


@router.post("/tasks/{task_id}/saved-answer")
def saved_answer(task_id: str, database: Database, attempt_id: str | None = Query(None, max_length=200),
                 note_only: bool = False):
    if note_only and attempt_id is None:
        raise HTTPException(422, "请指定要查看备注的记录")
    attempt = database.execute("SELECT * FROM attempt WHERE task_id=? AND submitted_at IS NOT NULL "
                               "AND (? IS NULL OR id=?) ORDER BY rowid DESC LIMIT 1",
                               (task_id, attempt_id, attempt_id)).fetchone()
    if attempt is None:
        raise HTTPException(404, "没有已提交的作答")
    if note_only:
        note = attempt["note"] or ""
        if note.strip():
            expose_answer(database, task_id, datetime.now(UTC), attempt_id=attempt["id"])
        return JSONResponse({"note": note}, headers={"Cache-Control": "no-store"})
    expose_answer(database, task_id, datetime.now(UTC), attempt_id=attempt['id'])
    return JSONResponse(_saved_record(database, attempt), headers={'Cache-Control': 'no-store'})


def _saved_record(database, attempt):
    evaluations = database.execute("SELECT * FROM evaluation WHERE attempt_id=? ORDER BY rowid DESC",
                                   (attempt["id"],)).fetchall()
    result = {"answer_text": attempt["answer_text"], "code_self_result": attempt["code_self_result"],
              "note": attempt["note"], "evaluations": [dict(row) for row in evaluations]}
    snapshot = guided_evidence(database, [attempt['id']]).get(attempt['id'])
    if snapshot:
        adopted = next((row for row in evaluations if row['adopted'] and row['rubric_version'] == GUIDED_RUBRIC), None)
        feedback = guided_feedback(adopted['raw_json']) if adopted else None
        result['theory_design'] = {**snapshot, 'part_feedback': feedback['parts'] if feedback else []}
    return result


@router.post("/attempts/{attempt_id}/evaluation")
def correct_evaluation(attempt_id: str, body: EvaluationCorrection, database: Database, idempotency_key: RequestKey):
    attempt = database.execute("SELECT a.id FROM attempt a JOIN task t ON t.id=a.task_id "
                               "JOIN question q ON q.id=t.question_id WHERE a.id=? "
                               "AND a.submitted_at IS NOT NULL AND q.question_type='theory'",
                               (attempt_id,)).fetchone()
    if attempt is None:
        raise HTTPException(404, "没有可更正的理论作答")
    from app.learning.practice import correct_theory_evaluation
    try:
        return correct_theory_evaluation(database, attempt_id, body.verdict, idempotency_key, body.expected_adoption)
    except IdempotencyConflictError as error:
        raise HTTPException(409, str(error)) from error


@router.post("/tasks/{task_id}/expose-answer")
def mark_answer_exposed(task_id: str, body: ExposureRequest, database: Database):
    from app.learning.reference_corrections import get_correction
    from app.learning.reference_state import verification

    with transaction(database):
        row = database.execute(
            "SELECT v.reference_text,v.id,t.question_id,q.question_type FROM task t "
            "JOIN question_version v ON v.id=t.question_version_id JOIN question q ON q.id=t.question_id WHERE t.id=?",
            (task_id,),
        ).fetchone()
        if row is None:
            raise HTTPException(404, "练习任务不存在")
        saved = None
        if body.record_id:
            saved = database.execute(
                'SELECT * FROM attempt WHERE task_id=? AND id=? AND question_version_id=? AND submitted_at IS NOT NULL',
                (task_id, body.record_id, row['id']),
            ).fetchone()
            if saved is None:
                raise HTTPException(404, "没有这条已提交的记录")
        attempt_id = expose_answer(database, task_id, datetime.now(UTC), attempt_id=body.record_id)
        resource = database.execute("SELECT materials_json FROM version_resources WHERE version_id=?", (row["id"],)).fetchone()
        materials = json.loads(resource[0]) if resource else []
        result = {"attempt_id": attempt_id, "answer_exposed": True, "reference_text": row["reference_text"],
                  'reference_correction': get_correction(database, row['id']),
                  'reference_verification': verification(database, row['id']),
                  "materials": [item for item in materials
                                if isinstance(item, dict) and item.get("role") == "reference"]}
        if body.include_saved and row['question_type'] == 'theory':
            if saved is None:
                saved = database.execute(
                    "SELECT a.* FROM attempt a JOIN task t ON t.id=a.task_id "
                    "WHERE t.question_id=? AND a.question_version_id=? AND a.submitted_at IS NOT NULL "
                    "ORDER BY (a.task_id=?) DESC,a.submitted_at DESC,a.rowid DESC LIMIT 1",
                    (row['question_id'], row['id'], task_id),
                ).fetchone()
            if saved is not None:
                result['saved_record'] = _saved_record(database, saved)
                result['saved_record'].pop('note')
                result['saved_record']['activity_date'] = saved['activity_date']
        return JSONResponse(result, headers={'Cache-Control': 'no-store'})


def _submission(task_id, body, request_key):
    # Request identity and submission time always come from the server.
    return Submission(task_id=task_id, request_key=request_key,
                      submitted_at=datetime.now(UTC),
                      **body.model_dump(exclude={'submitted_at'}))


@router.post("/tasks/{task_id}/code-submit")
def submit_code_answer(
    task_id: str,
    body: CodeSubmissionRequest,
    idempotency_key: RequestKey,
    database: Database,
):
    return submit_code(database, _submission(task_id, body, idempotency_key))


@router.post("/tasks/{task_id}/theory-submit")
def submit_theory_answer(
    task_id: str,
    body: TheorySubmissionRequest,
    idempotency_key: RequestKey,
    database: Database,
):
    return submit_theory(database, _submission(task_id, body, idempotency_key))


@router.post('/tasks/{task_id}/unable-submit')
def submit_unable_answer(task_id: str, body: UnableSubmissionRequest,
                         idempotency_key: RequestKey, database: Database):
    return submit_unable(database, _submission(task_id, body, idempotency_key))


@router.put('/tasks/{task_id}/mastery')
def update_mastery(task_id: str, body: MasteryRequest,
                   idempotency_key: RequestKey, database: Database):
    return set_mastery_level(database, task_id, body.mastery_level,
                             idempotency_key, body.expected_mastery_id)


@router.post("/questions/{question_id}/review")
def enter_question_review(
    question_id: str,
    body: ReviewRequest,
    database: Database,
    idempotency_key: OptionalRequestKey = None,
):
    version_id = None
    if body.task_id:
        task = database.execute('SELECT question_version_id FROM task WHERE id=? AND question_id=?',
                                (body.task_id, question_id)).fetchone()
        if not task:
            raise HTTPException(409, '题目与任务不匹配')
        version_id = task[0]
    round_id = add_question_to_review(database, question_id, body.entered_by, datetime.now(UTC),
                                    version_id, body.review_choice, body.expected_review_round_id,
                                    idempotency_key, body.task_id, body.happened_at.isoformat())
    return {"review_round_id": round_id}
