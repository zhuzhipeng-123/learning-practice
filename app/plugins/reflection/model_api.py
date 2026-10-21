import sqlite3
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Header
from pydantic import BaseModel

from app.core.model_jobs import ModelJobError
from app.core.plugin_runtime import execute_model as run_module_job
from app.routes.model_errors import model_error_response
from app.storage.dependencies import get_database

router = APIRouter(prefix='/api')
Database = Annotated[sqlite3.Connection, Depends(get_database)]
RequestKey = Annotated[str, Header(alias='Idempotency-Key')]
class ReflectionGeneration(BaseModel):
    activity_date: date


@router.post("/reflections/generate")
def generate_reflection(body: ReflectionGeneration, idempotency_key: RequestKey, database: Database):
    try:
        return run_module_job(database, "daily_reflection", body.activity_date.isoformat(), idempotency_key)
    except ModelJobError as error:
        return model_error_response(error, 409)
