import sqlite3
from datetime import UTC, date, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field

from app.learning.reflections import save_model_reflection, save_user_reflection
from app.storage.dependencies import get_database

router = APIRouter(prefix='/api')
Database = Annotated[sqlite3.Connection, Depends(get_database)]
RequestKey = Annotated[str, Header(alias='Idempotency-Key')]
class ReflectionRequest(BaseModel):
    activity_date: date
    content: str = Field(min_length=1, max_length=30000)
    covered_ids: list[str] = Field(default_factory=list)
    created_at: datetime
    expected_id: str | None = None


@router.post("/reflections/{author}")
def create_reflection(author: str, body: ReflectionRequest, database: Database,
                       idempotency_key: Annotated[str | None, Header(alias='Idempotency-Key')] = None):
    if author == "user":
        reflection_id = save_user_reflection(
            database, body.activity_date, body.content, datetime.now(UTC), idempotency_key, body.expected_id
        )
    elif author == "model":
        reflection_id = save_model_reflection(
            database,
            body.activity_date,
            body.content,
            body.covered_ids,
            body.created_at,
        )
    else:
        raise HTTPException(status_code=422, detail="unsupported reflection author")
    database.commit()
    return {"reflection_id": reflection_id}
