import sqlite3
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from pydantic import BaseModel, Field, StrictInt

from app.adapters.lark_cli import LarkCliError
from app.core.idempotency import IdempotencyConflictError
from app.core.model_jobs import ModelJobError
from app.core.plugin_runtime import execute_model as run_module_job
from app.plugins.sources.bootstrap import register_initial_sources
from app.plugins.sources.candidates import CandidateError, approve_candidate, reject_candidate
from app.plugins.sources.source_refresh import (
    alignment_request_status,
    queue_source_refresh,
    source_status,
)
from app.plugins.sources.sources import SourceRegistrationError, inspect_and_register_source
from app.routes.model_errors import model_error_response
from app.storage.dependencies import get_database, get_readonly_database, get_write_database

router = APIRouter(prefix='/api')
Database = Annotated[sqlite3.Connection, Depends(get_database)]
ReadDatabase = Annotated[sqlite3.Connection, Depends(get_readonly_database)]
AliasDatabase = Annotated[sqlite3.Connection, Depends(get_write_database)]
RequestKey = Annotated[str, Header(alias='Idempotency-Key')]

class SourceRequest(BaseModel):
    url: str
    question_type: Literal["code", "theory"]
    identity: Literal["bot", "user"] = "bot"



class AlignmentRequest(BaseModel):
    change_note: str = Field(default='', max_length=4000)


class SourceDisplayRequest(BaseModel):
    alias: str = Field(max_length=100)
    expected_revision: StrictInt = Field(ge=0)


@router.get('/sources/{source_id}/display')
def read_source_display(source_id: str, database: ReadDatabase, response: Response):
    from app.learning.source_display import source_display
    response.headers['Cache-Control'] = 'no-store'
    try:
        return source_display(database, source_id)
    except ValueError as error:
        raise HTTPException(404, str(error)) from error


@router.post('/sources/{source_id}/display')
def update_source_display(source_id: str, body: SourceDisplayRequest, database: AliasDatabase, request_key: RequestKey):
    from app.plugins.sources.display import save_source_display
    try:
        return save_source_display(database, source_id, body.alias, body.expected_revision, request_key)
    except ValueError as error:
        raise HTTPException(404, str(error)) from error



@router.post("/sources")
def add_source(body: SourceRequest, database: Database):
    try:
        source_id = inspect_and_register_source(
            database,
            body.url,
            body.question_type,
            body.identity,
        )
    except SourceRegistrationError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except LarkCliError as error:
        raise HTTPException(status_code=502, detail='飞书来源读取失败，请检查连接与读取权限后重试') from error
    scope = database.execute('SELECT wiki_url FROM source WHERE id=?', (source_id,)).fetchone()[0]
    return {"source_id": source_id, "scope": "wiki_tree" if '/wiki/' in scope else "docx"}



@router.post("/sources/bootstrap")
def bootstrap_sources(database: Database, request: Request = None):
    try:
        source_count = register_initial_sources(database)
    except (OSError, UnicodeError, ValueError, KeyError, TypeError) as error:
        raise HTTPException(422, '本地题源配置未能读取，请检查配置文件后重试') from error
    if request is not None:
        request.app.state.source_bootstrap_warning = None
    return {"status": "ok", "source_count": source_count}



@router.post("/sources/{source_id}/sync")
def sync_source(source_id: str, database: Database, idempotency_key: RequestKey,
                body: AlignmentRequest | None = None):
    try:
        return queue_source_refresh(database, source_id, force=True,
                                    change_note=body.change_note if body else '', request_key=idempotency_key)
    except IdempotencyConflictError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error



@router.get("/source-status")
def read_source_status(database: ReadDatabase):
    return {"sources": source_status(database)}



@router.get('/alignment-requests/{request_key}')
def read_alignment_request(request_key: str, database: ReadDatabase):
    try:
        return alignment_request_status(database, request_key)
    except ValueError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error



@router.post("/sources/align-all")
def align_all(database: Database, idempotency_key: RequestKey, body: AlignmentRequest | None = None):
    try:
        return queue_source_refresh(database, force=True, change_note=body.change_note if body else '',
                                    request_key=idempotency_key)
    except IdempotencyConflictError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error



class CandidateDecision(BaseModel):
    existing_question_id: str | None = None
    as_new: bool = False



@router.post("/candidates/{candidate_id}/approve")
def approve(candidate_id: str, database: Database, body: CandidateDecision | None = None):
    try:
        decision = body or CandidateDecision()
        return {"question_id": approve_candidate(database, candidate_id, decision.existing_question_id, decision.as_new)}
    except CandidateError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error



@router.post("/candidates/{candidate_id}/reject")
def reject(candidate_id: str, database: Database):
    try:
        reject_candidate(database, candidate_id)
    except CandidateError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return {"status": "rejected"}



@router.post("/sources/{source_id}/analyze")
def analyze_source(source_id: str, idempotency_key: RequestKey, database: Database):
    try:
        return run_module_job(database, "source_parsing", source_id, idempotency_key)
    except ModelJobError as error:
        return model_error_response(error, 409)
