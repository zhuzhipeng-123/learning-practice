import sqlite3
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field

from app.core.model_jobs import ModelJobError
from app.core.plan_requests import require_today_plan as _require_today_plan
from app.core.plugin_runtime import require_plugin, runtime_token
from app.learning.learning_clock import local_today
from app.learning.source_status import saved_source_status as source_status
from app.learning.task_allocation import ensure_daily_plan
from app.plugins.free_practice.free_practice import add_free_practice
from app.plugins.free_practice.free_requests import ORIGINAL_LIMIT, VARIANT_LIMIT, free_cards
from app.plugins.free_practice.practice_selection import select_by_description
from app.routes.model_errors import model_error_response
from app.storage.dependencies import get_database

router = APIRouter(prefix='/api')
Database = Annotated[sqlite3.Connection, Depends(get_database)]
RequestKey = Annotated[str, Header(alias='Idempotency-Key')]

class FreePracticeRequest(BaseModel):
    question_source: Literal['original', 'variant'] = 'original'
    question_type: Literal['code', 'theory'] | None = None
    plan_id: str | None = None
    theme: str = Field(default='', max_length=2000)
    count: int = Field(gt=0, le=ORIGINAL_LIMIT)
    mode: Literal['random', 'topic'] = 'random'
    only_new: bool = True



@router.post("/free-practice")
def create_free_practice(
    body: FreePracticeRequest,
    idempotency_key: RequestKey,
    database: Database,
):
    require_plugin(database, 'free_practice')
    owner_token = runtime_token(database)
    if body.plan_id:
        _require_today_plan(database, body.plan_id)
    only_new = True if body.question_source == 'original' else body.only_new
    if body.mode == 'topic' and not body.theme.strip():
        raise HTTPException(422, '请描述想练的内容，或选择完全随机')
    if body.question_source == 'variant' and (not body.question_type or body.count > VARIANT_LIMIT):
        raise HTTPException(422, f'变种题请选择代码或八股，每次生成1至{VARIANT_LIMIT}道')
    try:
        selected = select_by_description(database, body.theme, body.count, idempotency_key, only_new,
                                         question_type=body.question_type, owner_token=owner_token) if body.mode == 'topic' else None
    except (ValueError, ModelJobError) as error:
        raise HTTPException(409, str(error)) from error
    require_plugin(database, 'free_practice', expected_token=owner_token)
    plan_id = body.plan_id or ensure_daily_plan(database, local_today(), idempotency_key)['plan_id']
    if body.question_source == 'variant':
        from app.plugins.free_practice.practice_generation import generate_variants
        try:
            result = generate_variants(database, plan_id, body.theme if body.mode == 'topic' else '', body.count,
                                       body.question_type, body.only_new, idempotency_key, selected, owner_token=owner_token)
        except ModelJobError as error:
            return model_error_response(error, 502)
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        return {**result, 'tasks': free_cards(database, result['task_ids'])}
    result = add_free_practice(
        database,
        plan_id,
        body.theme if body.mode == 'topic' else '',
        body.count,
        idempotency_key,
        source_checked=False,
        used_cache=True,
        selected_ids=selected,
        only_new=only_new,
        question_type=body.question_type,
        owner_token=owner_token,
    )
    return {**result.__dict__, 'tasks': free_cards(database, result.task_ids),
            'freshness': {'used_cache': True, 'sources': source_status(database)}}
