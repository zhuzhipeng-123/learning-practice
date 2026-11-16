from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field, StrictBool, StrictInt

from app.core.idempotency import IdempotencyConflictError
from app.core.module_settings import module_state, save_module_state
from app.routes.dependencies import Database, ReadDatabase, RequestKey

router = APIRouter(prefix='/api/modules')


class ModuleStateRequest(BaseModel):
    desired_enabled: StrictBool
    expected_revision: StrictInt = Field(ge=1)


@router.get('')
def read_modules(database: ReadDatabase, response: Response):
    response.headers['Cache-Control'] = 'no-store'
    return module_state(database)


@router.post('/{plugin_id}')
def save_module(plugin_id: str, body: ModuleStateRequest, database: Database,
                idempotency_key: RequestKey, response: Response):
    response.headers['Cache-Control'] = 'no-store'
    try:
        return save_module_state(database, plugin_id, body.desired_enabled, body.expected_revision, idempotency_key)
    except (ValueError, IdempotencyConflictError) as error:
        raise HTTPException(409, str(error)) from error
