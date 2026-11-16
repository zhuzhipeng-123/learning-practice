from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.core.idempotency import IdempotencyConflictError
from app.learning.learning_clock import local_today
from app.routes.dependencies import Database, RequestKey, WriteDatabase

router = APIRouter(prefix="/api")


class AbandonSelection(BaseModel):
    id: str = Field(min_length=1, max_length=200)
    status: Literal['pending', 'in_progress']
    cancelled_at: str | None = Field(None, max_length=100)


class AbandonRequest(BaseModel):
    tasks: list[AbandonSelection] = Field(min_length=1, max_length=200)


class RecoverRequest(BaseModel):
    id: str = Field(min_length=1, max_length=200)
    cancelled_at: str | None = Field(None, max_length=100)


@router.post('/practice/recover')
def recover_practice(body: RecoverRequest, database: WriteDatabase, idempotency_key: RequestKey):
    from app.learning.task_management import recover_practice
    try:
        return recover_practice(database, body.id, body.cancelled_at, idempotency_key)
    except (ValueError, IdempotencyConflictError) as error:
        raise HTTPException(409, str(error)) from error


@router.post('/practice/abandon')
def abandon_practice(body: AbandonRequest, database: WriteDatabase, idempotency_key: RequestKey):
    from app.learning.task_management import abandon_practice
    try:
        return abandon_practice(database, [item.model_dump() for item in body.tasks], idempotency_key)
    except (ValueError, IdempotencyConflictError) as error:
        raise HTTPException(409, str(error)) from error


@router.post('/tasks/{task_id}/cancel')
def cancel_task(task_id: str, database: Database):
    from app.learning.task_management import cancel_unstarted_task
    try:
        return cancel_unstarted_task(database, task_id)
    except ValueError as error:
        raise HTTPException(409, str(error)) from error


@router.get('/day-status')
def day_status():
    return {'date': local_today().isoformat()}
