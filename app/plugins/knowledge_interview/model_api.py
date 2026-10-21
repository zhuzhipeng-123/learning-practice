import sqlite3
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, Query
from pydantic import BaseModel, Field

from app.core.model_jobs import ModelJobError
from app.core.plugin_runtime import execute_model as run_module_job
from app.routes.model_errors import model_error_response
from app.storage.dependencies import get_database


class InterviewReference(BaseModel):
    turn_id: str | None = Field(default=None, max_length=200)

router = APIRouter(prefix='/api')
Database = Annotated[sqlite3.Connection, Depends(get_database)]
RequestKey = Annotated[str, Header(alias='Idempotency-Key')]
class InterviewGeneration(BaseModel):
    expected_revision: str | None = Field(default=None, max_length=200)


@router.post('/interviews/{session_id}/reference/generate')
def complete_interview_reference(session_id: str, body: InterviewReference, database: Database):
    from app.plugins.knowledge_interview.interview_answers import generate_reference
    try:
        return generate_reference(database, session_id, body.turn_id)
    except ModelJobError as error:
        return model_error_response(error, 409)


@router.post("/interviews/{session_id}/generate/{kind}")
def generate_interview(session_id: str, kind: Literal["followup", "feedback"], idempotency_key: RequestKey, database: Database,
                       body: InterviewGeneration | None = None):
    try:
        result = run_module_job(database, "interview_" + kind, session_id, idempotency_key,
                                expected_revision=body.expected_revision if body else None)
        return {**result, 'turn_count': database.execute('SELECT COUNT(*) FROM interview_turn WHERE session_id=?', (session_id,)).fetchone()[0]}
    except ModelJobError as error:
        return model_error_response(error, 409)


@router.get('/interviews/{session_id}/conversation')
def read_live_conversation(session_id: str, database: Database, pending_revision: str | None = Query(None, max_length=200)):
    from app.learning.interview_conversation import live_conversation
    return live_conversation(database, session_id, pending_revision)
