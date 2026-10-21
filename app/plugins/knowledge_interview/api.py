import json
import sqlite3
from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field

from app.core.model_jobs import ModelJobError
from app.learning.interview import (
    InterviewError,
    add_turn,
    create_derived_theory_question,
    end_session,
    start_session,
)
from app.routes.model_errors import model_error_response
from app.storage.dependencies import get_database

router = APIRouter(prefix='/api')
Database = Annotated[sqlite3.Connection, Depends(get_database)]
RequestKey = Annotated[str, Header(alias='Idempotency-Key')]
class TurnRequest(BaseModel):
    role: Literal["user"]
    content: str = Field(min_length=1, max_length=30000)
    created_at: datetime
    expected_revision: str | None = Field(default=None, max_length=200)


class InterviewStartRequest(BaseModel):
    task_id: str
    created_at: datetime


class InterviewEndRequest(BaseModel):
    ended_at: datetime


class DerivedQuestionRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=4000)
    reference_text: str = Field(min_length=1, max_length=20000)
    category_path: str = Field(max_length=1000)
    confirmed_by_user: bool
    created_at: datetime
    turn_id: str | None = None
    reference_verified: bool = False


class ReviewPreviewRequest(BaseModel):
    turn_id: str


class InterviewPoolRequest(BaseModel):
    pool: Literal['review', 'classic', 'original'] = 'review'
    job_focus: str = Field(default='', max_length=2000)


class InterviewCodeRequest(BaseModel):
    result: Literal['can_solve', 'cannot_solve']
    note: str = Field(default='', max_length=20000)


@router.post('/interviews/{session_id}/code-assessment')
def interview_code_assessment(session_id: str, body: InterviewCodeRequest, database: Database,
                              idempotency_key: Annotated[str, Header(alias='Idempotency-Key')]):
    from app.learning.interview_assessment import assess_code
    return assess_code(database, session_id, body.result, body.note, idempotency_key)


class InterviewChoice(BaseModel):
    question_id: str | None = None
    custom_question: str = Field(default='', max_length=4000)
    job_focus: str = Field(default='', max_length=2000)


class InterviewDirection(BaseModel):
    mode: Literal['suggest', 'opening']
    direction: str = Field(default='', max_length=2000)
    job_focus: str = Field(default='', max_length=2000)
    avoid: list[str] = Field(default_factory=list, max_length=12)


@router.post('/interviews/direction')
def interview_direction(body: InterviewDirection, database: Database,
                        idempotency_key: Annotated[str, Header(alias='Idempotency-Key')]):
    from app.plugins.knowledge_interview.interview_setup import prepare_direction
    try:
        return prepare_direction(database, body.mode, body.direction, body.job_focus, body.avoid, idempotency_key)
    except ModelJobError as error:
        return model_error_response(error, 502)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.post('/interviews/prepare')
def prepare_interview(body: InterviewChoice, database: Database, idempotency_key: Annotated[str, Header(alias='Idempotency-Key')]):
    from app.plugins.knowledge_interview.interview_setup import prepare_interview
    try:
        return prepare_interview(database, body.question_id, body.custom_question, body.job_focus, idempotency_key)
    except (ValueError, InterviewError) as error:
        raise HTTPException(409, str(error)) from error


@router.post('/interviews/pool')
def pool_interview(body: InterviewPoolRequest, database: Database,
                   idempotency_key: Annotated[str, Header(alias='Idempotency-Key')]):
    from app.plugins.knowledge_interview.interview_setup import prepare_pool_interview
    try:
        return prepare_pool_interview(database, body.pool, body.job_focus, idempotency_key)
    except (ValueError, InterviewError) as error:
        raise HTTPException(409, str(error)) from error


@router.post("/interviews")
def create_interview(body: InterviewStartRequest, database: Database):
    try:
        return {"session_id": start_session(database, body.task_id, body.created_at)}
    except InterviewError as error:
        raise HTTPException(409, str(error)) from error


@router.post("/interviews/{session_id}/turns")
def create_turn(session_id: str, body: TurnRequest, database: Database,
                idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None):
    try:
        turn_id = add_turn(database, session_id, body.role, body.content, datetime.now(UTC), idempotency_key, body.expected_revision)
    except InterviewError as error:
        raise HTTPException(409, str(error)) from error
    return {"turn_id": turn_id, 'turn_count': database.execute('SELECT COUNT(*) FROM interview_turn WHERE session_id=?', (session_id,)).fetchone()[0]}


@router.post("/interviews/{session_id}/end")
def close_interview(session_id: str, body: InterviewEndRequest, database: Database):
    end_session(database, session_id, body.ended_at)
    return {"status": "ended"}


@router.post("/interviews/{session_id}/derived")
def create_derived(session_id: str, body: DerivedQuestionRequest, database: Database,
                   idempotency_key: Annotated[str, Header(alias='Idempotency-Key')]):
    question_id = create_derived_theory_question(
        database,
        session_id,
        body.prompt,
        body.reference_text,
        body.category_path,
        body.confirmed_by_user,
        datetime.now(UTC),
        body.turn_id,
        idempotency_key,
        body.reference_verified,
    )
    result = json.loads(database.execute('SELECT result_json FROM idempotency_record WHERE request_key=?', (idempotency_key,)).fetchone()[0])
    if 'version_id' not in result:
        result['version_id'] = database.execute('SELECT id FROM question_version WHERE question_id=? ORDER BY rowid LIMIT 1', (question_id,)).fetchone()[0]
    return {**result, 'current_version_id': database.execute('SELECT current_version_id FROM question WHERE id=?', (question_id,)).fetchone()[0]}


@router.post('/interviews/{session_id}/review-preview')
def review_preview(session_id: str, body: ReviewPreviewRequest, database: Database,
                   idempotency_key: Annotated[str, Header(alias='Idempotency-Key')]):
    from app.plugins.knowledge_interview.interview_review import preview_review
    try:
        return preview_review(database, session_id, body.turn_id, idempotency_key)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    except ModelJobError as error:
        return model_error_response(error, 502)


@router.post('/interviews/{session_id}/review-main')
def review_interview_main(session_id: str, database: Database):
    from app.plugins.knowledge_interview.interview_review import review_main_question
    return {'review_round_id': review_main_question(database, session_id)}
