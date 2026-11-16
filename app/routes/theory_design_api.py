"""Resident status and explicit recovery for optional theory design work."""
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.core.idempotency import IdempotencyConflictError
from app.domain import MasteryLevel
from app.learning.theory_attempt_binding import TheoryBindingConflict
from app.learning.theory_design_answers import DesignProgress
from app.learning.theory_design_contract import TheoryDesignError
from app.learning.theory_design_dispatch import design_worker, dispatch_design
from app.learning.theory_design_help import reveal_design_help
from app.learning.theory_design_progress import read_design_progress, save_design_progress
from app.learning.theory_design_state import read_design_state, request_design_retry
from app.learning.theory_design_submission import submit_design_progress
from app.routes.dependencies import BoundedRequestKey, ReadDatabase, WriteDatabase

router = APIRouter(prefix='/api/tasks')


class DesignRetryRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    expected_design_id: str = Field(min_length=1, max_length=200)


@router.get('/{task_id}/theory-design')
def theory_design_status(task_id: str, response: Response, database: ReadDatabase):
    response.headers['Cache-Control'] = 'no-store'
    try:
        return read_design_state(database, task_id)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error


@router.post('/{task_id}/theory-design/retry')
def retry_theory_design(task_id: str, body: DesignRetryRequest, response: Response,
                        database: WriteDatabase, request_key: BoundedRequestKey):
    response.headers['Cache-Control'] = 'no-store'
    try:
        queued = request_design_retry(database, task_id, body.expected_design_id, request_key)
        if queued and (worker := design_worker(database)) is not None:
            dispatch_design(database, worker, body.expected_design_id)
        return read_design_state(database, task_id)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except (ValueError, IdempotencyConflictError) as error:
        raise HTTPException(409, str(error)) from error


class DesignHelpRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    design_id: str = Field(min_length=1, max_length=200)
    part_key: str = Field(min_length=1, max_length=40)
    kind: Literal['clarification', 'hint', 'explanation']


@router.post('/{task_id}/theory-design/help')
def theory_design_help(task_id: str, body: DesignHelpRequest, response: Response, database: WriteDatabase):
    response.headers['Cache-Control'] = 'no-store'
    try:
        return reveal_design_help(database, task_id, body.design_id, body.part_key, body.kind, datetime.now(UTC))
    except TheoryBindingConflict as error:
        raise HTTPException(409, str(error)) from error
    except LookupError as error:
        raise HTTPException(404, str(error)) from error


class DraftRequest(DesignProgress):
    design_id: str = Field(min_length=1, max_length=200)
    expected_revision: int = Field(ge=1)

    def progress(self):
        return self.model_dump(include={'answers', 'note'})


class FinalRequest(DraftRequest):
    mastery_level: MasteryLevel | None = None
    review_choice: Literal['keep_existing', 'use_current'] | None = None
    expected_review_round_id: str | None = Field(default=None, max_length=200)


@router.get('/{task_id}/theory-design/draft')
def theory_design_draft(task_id: str, response: Response, database: ReadDatabase):
    response.headers['Cache-Control'] = 'no-store'
    try:
        return read_design_progress(database, task_id)
    except TheoryBindingConflict as error:
        raise HTTPException(409, str(error)) from error


@router.put('/{task_id}/theory-design/draft')
def save_theory_design_draft(task_id: str, body: DraftRequest, response: Response,
                             database: WriteDatabase, request_key: BoundedRequestKey):
    response.headers['Cache-Control'] = 'no-store'
    try:
        return save_design_progress(database, task_id, body.design_id, body.expected_revision,
                                    body.progress(), request_key)
    except (TheoryBindingConflict, IdempotencyConflictError) as error:
        raise HTTPException(409, str(error)) from error
    except (TheoryDesignError, ValidationError) as error:
        raise HTTPException(422, '请检查分题状态、答案和备注长度；当前输入仍保留') from error


@router.post('/{task_id}/theory-design/submit')
def submit_theory_design(task_id: str, body: FinalRequest, response: Response,
                         database: WriteDatabase, request_key: BoundedRequestKey):
    response.headers['Cache-Control'] = 'no-store'
    try:
        return submit_design_progress(database, task_id, body.design_id, body.expected_revision,
                                      body.progress(), request_key, mastery_level=body.mastery_level,
                                      review_choice=body.review_choice,
                                      expected_review_round_id=body.expected_review_round_id)
    except (TheoryBindingConflict, IdempotencyConflictError) as error:
        raise HTTPException(409, str(error)) from error
    except (TheoryDesignError, ValidationError) as error:
        raise HTTPException(422, '请回答每个小问或明确选择不会，检查答文和备注长度') from error
