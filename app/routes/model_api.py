import sqlite3
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field

from app.core.llm_config import (
    agnes_configured,
    configured_modules,
    get_module_settings_view,
    save_module_config,
)
from app.core.model_budget import OUTPUT_TOKEN_MAX, OUTPUT_TOKEN_MIN
from app.storage.dependencies import get_database
from app.storage.transactions import transaction

router = APIRouter(prefix="/api")
Database = Annotated[sqlite3.Connection, Depends(get_database)]
RequestKey = Annotated[str, Header(alias="Idempotency-Key")]


class ModuleSettings(BaseModel):
    model: str = Field(min_length=1, max_length=200)
    prompt: str = Field(min_length=1, max_length=16_000)
    max_tokens: int = Field(ge=OUTPUT_TOKEN_MIN, le=OUTPUT_TOKEN_MAX)


class InterviewReference(BaseModel):
    turn_id: str | None = Field(default=None, max_length=200)


@router.post('/interviews/{session_id}/reference')
def read_interview_reference(session_id: str, body: InterviewReference, database: Database):
    from app.learning.interview_references import view_reference
    return view_reference(database, session_id, body.turn_id)


@router.post('/model-reflections/{reflection_id}/view')
def read_model_reflection(reflection_id: str, database: Database):
    from app.learning.reflections import view_model_reflection
    row = database.execute("SELECT id FROM reflection WHERE id=? AND author='model'", (reflection_id,)).fetchone()
    if not row:
        raise HTTPException(404, '这份模型复盘不存在')
    return view_model_reflection(database, row[0], datetime.now(UTC))


@router.post("/interviews/{session_id}/dialogue")
def read_dialogue(session_id: str, database: Database):
    row = database.execute("SELECT t.question_id FROM task t JOIN interview_session s ON s.task_id=t.id WHERE s.id=?", (session_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "面试会话不存在")
    with transaction(database):
        database.execute("INSERT OR IGNORE INTO question_exposure VALUES (?,?)", (row[0], datetime.now(UTC).isoformat()))
        turns = database.execute("SELECT it.id,it.role,it.content,EXISTS(SELECT 1 FROM model_job j WHERE j.result_id=it.id AND j.purpose='interview_feedback') AS is_feedback "
                                 "FROM interview_turn it WHERE it.session_id=? ORDER BY it.rowid", (session_id,)).fetchall()
    return {"turns": [dict(turn) for turn in turns]}


@router.get("/model-settings")
def model_settings(database: Database):
    return {
        "modules": [get_module_settings_view(database, module) for module in configured_modules(database)],
        "credential_configured": agnes_configured(),
    }


@router.post("/model-settings/{module}")
def update_model_settings(module: str, body: ModuleSettings, database: Database):
    try:
        return save_module_config(database, module, **body.model_dump())
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
