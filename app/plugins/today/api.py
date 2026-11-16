from datetime import date

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.core.idempotency import IdempotencyConflictError
from app.core.plan_requests import require_today_plan as _require_today_plan
from app.learning.learning_clock import local_today
from app.learning.source_status import saved_source_status as source_status
from app.learning.theory_design_dispatch import dispatch_allocated_designs
from app.plugins.today.plan_editing import update_daily_plan
from app.plugins.today.tasks import create_daily_plan, fill_daily_plan
from app.routes.dependencies import Database, OptionalRequestKey, RequestKey

router = APIRouter(prefix='/api')

class PlanRequest(BaseModel):
    plan_date: date
    code_target: int = Field(ge=0, le=100)
    theory_target: int = Field(ge=0, le=100)
    module_quotas: dict[str, int] = Field(default_factory=dict)
    theory_scope: list[str] | None = None
    theory_catalog_version: str | None = Field(None, max_length=100)
    expected_state: dict | None = None
    fresh_batch: bool = False
    adopt_legacy: bool = False
    expected_batch: str | None = Field(None, max_length=200)
    old_percent: int | None = Field(None, ge=0, le=100, strict=True)


class FillRequest(BaseModel):
    module_quotas: dict[str, int] | None = None
    theory_scope: list[str] | None = None
    theory_catalog_version: str | None = Field(None, max_length=100)


def _allocate(database, operation, *args, **kwargs):
    pending = []
    result = operation(database, *args, design_tasks=pending, **kwargs)
    dispatch_allocated_designs(database, pending)
    return result


@router.put('/plans/{plan_id}')
def edit_plan(plan_id: str, body: PlanRequest, database: Database,
              idempotency_key: OptionalRequestKey = None):
    plan = database.execute('SELECT plan_date FROM daily_plan WHERE id=?', (plan_id,)).fetchone()
    if not plan or plan[0] != body.plan_date.isoformat():
        raise HTTPException(409, '只可调整今天的计划，历史计划保留')
    try:
        if body.adopt_legacy:
            from app.plugins.today.current_practice import adopt_legacy_daily_batch
            if not idempotency_key or not body.expected_batch:
                raise ValueError('采用旧题单需要请求标识，请刷新后重试')
            return adopt_legacy_daily_batch(database, body.plan_date, idempotency_key, body.expected_batch)
        if body.fresh_batch:
            from app.plugins.today.current_practice import draw_daily_batch
            if not idempotency_key:
                raise ValueError('新题单需要请求标识，请刷新后重试')
            return _allocate(database, draw_daily_batch, body.plan_date, body.code_target, body.theory_target,
                                    body.module_quotas, idempotency_key, body.expected_batch,
                                    body.theory_scope, body.theory_catalog_version, body.old_percent)
        return _allocate(database, update_daily_plan, plan_id, body.code_target, body.theory_target, body.module_quotas,
                                 idempotency_key, body.expected_state, local_today(),
                                 body.theory_scope, body.theory_catalog_version)
    except (ValueError, IdempotencyConflictError) as error:
        raise HTTPException(409, str(error)) from error


@router.post("/plans/{plan_id}/fill")
def fill_plan(plan_id: str, database: Database, body: FillRequest | None = None):
    _require_today_plan(database, plan_id)
    try:
        return _allocate(database, fill_daily_plan, plan_id, body.module_quotas if body else None,
                               body.theory_scope if body else None,
                               body.theory_catalog_version if body else None)
    except ValueError as error:
        raise HTTPException(409, str(error)) from error


@router.post("/plans")
def create_plan(
    body: PlanRequest,
    idempotency_key: RequestKey,
    database: Database,
):
    try:
        if body.fresh_batch:
            from app.plugins.today.current_practice import draw_daily_batch
            return _allocate(database, draw_daily_batch, body.plan_date, body.code_target, body.theory_target,
                                    body.module_quotas, idempotency_key, body.expected_batch,
                                    body.theory_scope, body.theory_catalog_version, body.old_percent)
        result = _allocate(
            database,
            create_daily_plan,
            body.plan_date,
            body.code_target,
            body.theory_target,
            body.module_quotas,
            idempotency_key,
            required_date=local_today(),
            theory_scope=body.theory_scope,
            theory_catalog_version=body.theory_catalog_version,
        )
        return {**result, "freshness": {"used_cache": True, "sources": source_status(database), "refreshing": []}}
    except (ValueError, IdempotencyConflictError) as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@router.post('/practice/restore')
def restore_today(database: Database):
    from app.plugins.today.current_practice import restore_daily
    return {'batch': restore_daily(database)}


@router.get('/practice/current')
def current_today(database: Database):
    from app.plugins.today.current_practice import restore_daily
    return {'batch': restore_daily(database)}
