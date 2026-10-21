import sqlite3
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Response

from app.core.idempotency import IdempotencyConflictError
from app.learning.learning_clock import local_now, local_today
from app.learning.review_tasks import start_review_task
from app.plugins.review.suggestions import review_suggestions
from app.storage.dependencies import get_database, get_readonly_database

router = APIRouter(prefix='/api')
Database = Annotated[sqlite3.Connection, Depends(get_database)]
RequestKey = Annotated[str, Header(alias='Idempotency-Key')]


@router.get('/review/suggestions')
def suggestions(response: Response, database: Annotated[sqlite3.Connection, Depends(get_readonly_database)]):
    response.headers['Cache-Control'] = 'no-store'
    fields = ('question_id','review_round_id','basis_id','question_version_id','old_basis','algorithm',
              'suggested_at','reason','eligible_now','blocker','blocker_label','action_url','group',
              'valid_date_count','valid_dates','future_exposure_count','today_pass')
    return {'items':[{key:row[key] for key in fields} for row in review_suggestions(database, now=local_now())]}

@router.post("/questions/{question_id}/start-review")
def start_review(question_id: str, idempotency_key: RequestKey, database: Database):
    try:
        return start_review_task(database, question_id, local_today(), idempotency_key)
    except IdempotencyConflictError as error:
        raise HTTPException(409, '上次复习请求已不适用于当前操作。请再点一次“练这一题”；已有任务和记录保留。') from error
    except ValueError as error:
        raise HTTPException(409, str(error)) from error
