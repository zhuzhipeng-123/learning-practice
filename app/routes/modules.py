import sqlite3
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Response
from pydantic import BaseModel, Field, StrictBool, StrictInt

from app.core.idempotency import IdempotencyConflictError
from app.core.module_settings import module_state, save_module_state
from app.storage.dependencies import get_database, get_readonly_database

router = APIRouter(prefix='/api/modules')
ReadDatabase = Annotated[sqlite3.Connection, Depends(get_readonly_database)]
Database = Annotated[sqlite3.Connection, Depends(get_database)]


class ModuleStateRequest(BaseModel):
    desired_enabled: StrictBool
    expected_revision: StrictInt = Field(ge=1)


@router.get('')
def read_modules(database: ReadDatabase, response: Response):
    response.headers['Cache-Control'] = 'no-store'
    return module_state(database)


@router.post('/{plugin_id}')
def save_module(plugin_id: str, body: ModuleStateRequest, database: Database,
                idempotency_key: Annotated[str, Header(alias='Idempotency-Key')], response: Response):
    response.headers['Cache-Control'] = 'no-store'
    try:
        return save_module_state(database, plugin_id, body.desired_enabled, body.expected_revision, idempotency_key)
    except (ValueError, IdempotencyConflictError) as error:
        raise HTTPException(409, str(error)) from error
