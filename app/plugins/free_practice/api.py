from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.core.model_jobs import ModelJobError
from app.core.plan_requests import require_today_plan as _require_today_plan
from app.core.plugin_runtime import require_plugin, runtime_token
from app.learning.learning_clock import local_today
from app.learning.source_status import saved_source_status as source_status
from app.learning.task_allocation import ensure_daily_plan
from app.learning.theory_design_dispatch import dispatch_allocated_designs
from app.plugins.free_practice.free_requests import (
    ORIGINAL_LIMIT,
    VARIANT_LIMIT,
    allocate_free_request,
    free_cards,
    select_free_request,
)
from app.routes.dependencies import Database, RequestKey
from app.routes.model_errors import model_error_response

router = APIRouter(prefix='/api')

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
    if body.mode == 'topic' and not body.theme.strip():
        raise HTTPException(422, '请描述想练的内容，或选择完全随机')
    if body.question_source == 'variant' and (not body.question_type or body.count > VARIANT_LIMIT):
        raise HTTPException(422, f'变种题请选择代码或八股，每次生成1至{VARIANT_LIMIT}道')
    spec = body.model_dump()
    try:
        selected = select_free_request(database, spec, idempotency_key, owner_token=owner_token)
    except (ValueError, ModelJobError) as error:
        raise HTTPException(409, str(error)) from error
    require_plugin(database, 'free_practice', expected_token=owner_token)
    plan_id = body.plan_id or ensure_daily_plan(database, local_today(), idempotency_key)['plan_id']
    if body.question_source == 'variant':
        try:
            result = allocate_free_request(database, plan_id, spec, idempotency_key, selected,
                                           owner_token=owner_token)
        except ModelJobError as error:
            return model_error_response(error, 502)
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        return {**result, 'tasks': free_cards(database, result['task_ids'])}
    result = allocate_free_request(database, plan_id, spec, idempotency_key, selected,
                                   owner_token=owner_token)
    dispatch_allocated_designs(database, result.task_ids)
    return {**result.__dict__, 'tasks': free_cards(database, result.task_ids),
            'freshness': {'used_cache': True, 'sources': source_status(database)}}
