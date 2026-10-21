"""Explicit project interview commands; query-only preparation and status."""
import sqlite3
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, Query, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from app.core.model_jobs import ModelJobError
from app.plugins.career_interview import sessions
from app.plugins.career_interview.continuation import run_request
from app.routes.model_errors import model_error_response
from app.storage.dependencies import get_readonly_database, get_write_database

ReadDatabase=Annotated[sqlite3.Connection,Depends(get_readonly_database)]
WriteDatabase=Annotated[sqlite3.Connection,Depends(get_write_database)]
RequestKey=Annotated[str,Header(alias='Idempotency-Key',min_length=1,max_length=200)]
Identity=Annotated[str,Field(min_length=1,max_length=200)]


class StrictRequest(BaseModel):
    model_config=ConfigDict(extra='forbid')


class Selection(StrictRequest):
    resume_version_id: Identity
    experience_ids: list[Identity]=Field(default_factory=list,max_length=3)
    claim_ids: list[Identity]=Field(default_factory=list,max_length=3)
    evidence_ids: list[Identity]=Field(default_factory=list,max_length=10)
    jd_version_id: Identity | None=None


class Preparation(StrictRequest):
    selection: Selection
    direction: str=Field(default='',max_length=1000)


class StartRequest(Preparation):
    fingerprint: str=Field(min_length=64,max_length=64,pattern='^[0-9a-f]{64}$')


class Revision(StrictRequest):
    expected_revision: int=Field(ge=0,strict=True)


class AnswerRequest(Revision):
    reply_to_turn_id: Identity
    content: str=Field(min_length=1,max_length=20000)


class RevealRequest(Revision):
    kind: Literal['dialogue','materials','checkpoints','feedback']
    page: int=Field(default=1,ge=1,strict=True)
    feedback_id: Identity | None=None


class ModelRequest(Revision):
    conversation_revision: int | None=Field(default=None,ge=2,strict=True)


def configure_api(career):
    router=APIRouter(prefix='/api/career/interviews')

    @router.get('/preparation')
    def preparation(database: ReadDatabase,response: Response,resume_version_id: str | None=Query(None,max_length=200),page: int=Query(1,ge=1)):
        response.headers['Cache-Control']='no-store';database.execute('BEGIN')
        return career.interview_catalog(database,resume_version_id,page=page)

    @router.post('/preview')
    def preview(values: Preparation,database: ReadDatabase,response: Response):
        response.headers['Cache-Control']='no-store';database.execute('BEGIN')
        return sessions.preview(database,career,values.selection.model_dump(),values.direction)

    @router.post('/start')
    def start(values: StartRequest,database: WriteDatabase,idempotency_key: RequestKey):
        return sessions.start(database,career,values.selection.model_dump(),values.direction,values.fingerprint,idempotency_key)

    @router.get('/{session_id}/status')
    def status(session_id: str,database: ReadDatabase,response: Response,feedback_page: int=Query(1,ge=1)):
        response.headers['Cache-Control']='no-store';database.execute('BEGIN')
        return sessions.status(database,session_id,feedback_page=feedback_page)

    @router.post('/{session_id}/opening')
    def opening(session_id: str,database: WriteDatabase):
        try:return sessions.run_opening(database,session_id)
        except ModelJobError as error:return model_error_response(error)

    @router.post('/{session_id}/answers')
    def answer(session_id: str,values: AnswerRequest,database: WriteDatabase,idempotency_key: RequestKey):
        return sessions.answer(database,session_id,values.expected_revision,values.reply_to_turn_id,values.content,idempotency_key)

    @router.post('/{session_id}/end')
    def end(session_id: str,values: Revision,database: WriteDatabase,idempotency_key: RequestKey):
        return sessions.end(database,session_id,values.expected_revision,idempotency_key)

    def model_action(session_id,values,database,key,purpose):
        try:return run_request(database,session_id,purpose,values.expected_revision,values.conversation_revision,key)
        except ModelJobError as error:
            # A failed model execution is explicitly resumable on its frozen job/configuration.
            return JSONResponse({'detail':str(error),'request_state':'pending'},status_code=429 if error.retry_at else 502)

    @router.post('/{session_id}/followup')
    def followup(session_id: str,values: ModelRequest,database: WriteDatabase,idempotency_key: RequestKey):
        return model_action(session_id,values,database,idempotency_key,'career_followup')

    @router.post('/{session_id}/feedback')
    def feedback(session_id: str,values: ModelRequest,database: WriteDatabase,idempotency_key: RequestKey):
        return model_action(session_id,values,database,idempotency_key,'career_feedback')

    @router.post('/{session_id}/reveal')
    def reveal(session_id: str,values: RevealRequest,database: WriteDatabase,idempotency_key: RequestKey):
        return sessions.reveal(database,session_id,values.expected_revision,values.kind,idempotency_key,page=values.page,feedback_id=values.feedback_id)

    return router
