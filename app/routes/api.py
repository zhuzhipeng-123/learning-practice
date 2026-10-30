import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from app.core.idempotency import IdempotencyConflictError
from app.domain import MasteryLevel, Submission
from app.learning.learning_clock import local_today
from app.learning.materials import archived_bytes_match, material_closure, materials_for_role
from app.learning.practice import (
    add_question_to_review,
    expose_answer,
    set_mastery_level,
    start_attempt,
    submit_code,
    submit_theory,
    submit_unable,
)
from app.storage.dependencies import get_database, get_write_database

router = APIRouter(prefix="/api")
Database = Annotated[sqlite3.Connection, Depends(get_database)]
WriteDatabase = Annotated[sqlite3.Connection, Depends(get_write_database)]
RequestKey = Annotated[str, Header(alias="Idempotency-Key")]


@router.post('/tasks/{task_id}/previous-note')
def previous_note(task_id: str, database: WriteDatabase):
    from app.learning.daily_context import read_previous_note
    try:
        return JSONResponse(read_previous_note(database, task_id), headers={'Cache-Control':'no-store'})
    except ValueError as error:
        raise HTTPException(404, str(error)) from error


class StartRequest(BaseModel):
    entry_mode: str
    started_at: datetime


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


class ExposureRequest(BaseModel):
    exposed_at: datetime


class CodeSubmissionRequest(BaseModel):
    submitted_at: datetime
    entry_mode: str
    code_self_result: Literal["can_solve", "cannot_solve"]
    answer_text: str | None = Field(default=None, max_length=30000)
    note: str | None = Field(default=None, max_length=20000)
    mastery_level: MasteryLevel | None = None
    review_choice: Literal['keep_existing', 'use_current'] | None = None
    expected_review_round_id: str | None = None


class TheorySubmissionRequest(BaseModel):
    submitted_at: datetime
    entry_mode: str
    answer_text: str = Field(min_length=1, max_length=30000)
    note: str | None = Field(default=None, max_length=20000)
    mastery_level: MasteryLevel | None = None


class UnableSubmissionRequest(BaseModel):
    submitted_at: datetime
    entry_mode: str
    mastery_level: MasteryLevel
    note: str | None = Field(default=None, max_length=20000)
    review_choice: Literal['keep_existing', 'use_current'] | None = None
    expected_review_round_id: str | None = None


class MasteryRequest(BaseModel):
    mastery_level: MasteryLevel
    expected_mastery_id: str | None


class ReviewRequest(BaseModel):
    entered_by: str
    happened_at: datetime
    task_id: str | None = None
    review_choice: Literal['keep_existing', 'use_current'] | None = None
    expected_review_round_id: str | None = None


class EvaluationCorrection(BaseModel):
    expected_adoption: str | None = None
    verdict: Literal["aligned", "needs_review", "unable_to_assess"]


class ClassicRequest(BaseModel):
    is_classic: bool
    expected_is_classic: bool | None = None


class KnowledgeReadRequest(BaseModel):
    version_id: str | None = None


class KnowledgeEditRequest(BaseModel):
    expected_version_id: str
    prompt: str = Field(min_length=1, max_length=4000)
    reference_text: str = Field(min_length=1, max_length=20000)
    category_path: str = Field(max_length=1000)
    reference_verified: bool = False


class ReferenceCorrectionRequest(BaseModel):
    content: str = Field(min_length=10, max_length=8000)
    sources: list[str] = Field(min_length=1, max_length=10)
    expected_id: str


@router.post('/questions/{question_id}/knowledge')
def read_question_knowledge(question_id: str, body: KnowledgeReadRequest, database: Database):
    from app.learning.knowledge_editing import read_knowledge
    try:
        return read_knowledge(database, question_id, body.version_id)
    except ValueError as error:
        raise HTTPException(404, str(error)) from error


@router.put('/questions/{question_id}/knowledge')
def edit_question_knowledge(question_id: str, body: KnowledgeEditRequest, database: Database, idempotency_key: RequestKey):
    from app.learning.knowledge_editing import edit_knowledge
    try:
        result = edit_knowledge(database, question_id, **body.model_dump(), request_key=idempotency_key)
        return {**result, 'current_version_id': database.execute('SELECT current_version_id FROM question WHERE id=?', (question_id,)).fetchone()[0]}
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.put('/versions/{version_id}/correction')
def edit_reference_correction(version_id: str, body: ReferenceCorrectionRequest, database: Database, idempotency_key: RequestKey):
    from app.learning.reference_corrections import save_correction
    try:
        return save_correction(database, version_id, body.content, body.sources, idempotency_key, body.expected_id)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.get('/questions/{question_id}/classic')
def get_classic(question_id: str, database: Database):
    row = database.execute('SELECT is_classic FROM question WHERE id=?', (question_id,)).fetchone()
    if row is None:
        raise HTTPException(404, '题目不存在')
    return {'is_classic': bool(row['is_classic'])}


@router.post('/questions/{question_id}/classic')
def mark_classic(question_id: str, body: ClassicRequest, database: Database,
                 idempotency_key: str | None = Header(default=None, alias='Idempotency-Key')):
    from app.services.classic import set_classic
    try:
        return set_classic(database, question_id, body.is_classic,
                           body.expected_is_classic, idempotency_key)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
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


@router.post("/tasks/{task_id}/attempts")
def start_task_attempt(
    task_id: str,
    body: StartRequest,
    database: Database,
):
    return {"attempt_id": start_attempt(database, task_id, body.entry_mode, datetime.now(UTC))}


@router.post("/tasks/{task_id}/saved-answer")
def saved_answer(task_id: str, database: Database):
    attempt = database.execute("SELECT * FROM attempt WHERE task_id=? AND submitted_at IS NOT NULL "
                               "ORDER BY rowid DESC LIMIT 1", (task_id,)).fetchone()
    if attempt is None:
        raise HTTPException(404, "没有已提交的作答")
    expose_answer(database, task_id, datetime.now(UTC))
    evaluations = database.execute("SELECT * FROM evaluation WHERE attempt_id=? ORDER BY rowid DESC",
                                   (attempt["id"],)).fetchall()
    return {"answer_text": attempt["answer_text"], "code_self_result": attempt["code_self_result"],
            "note": attempt["note"], "evaluations": [dict(row) for row in evaluations]}


@router.post("/attempts/{attempt_id}/evaluation")
def correct_evaluation(attempt_id: str, body: EvaluationCorrection, database: Database, idempotency_key: RequestKey):
    attempt = database.execute("SELECT a.id FROM attempt a JOIN task t ON t.id=a.task_id "
                               "JOIN question q ON q.id=t.question_id WHERE a.id=? "
                               "AND a.submitted_at IS NOT NULL AND q.question_type='theory'",
                               (attempt_id,)).fetchone()
    if attempt is None:
        raise HTTPException(404, "没有可更正的理论作答")
    from app.learning.practice import correct_theory_evaluation
    try:
        return correct_theory_evaluation(database, attempt_id, body.verdict, idempotency_key, body.expected_adoption)
    except IdempotencyConflictError as error:
        raise HTTPException(409, str(error)) from error


@router.post("/tasks/{task_id}/expose-answer")
def mark_answer_exposed(task_id: str, body: ExposureRequest, database: Database):
    from app.learning.reference_corrections import get_correction
    from app.learning.reference_state import verification
    attempt_id = expose_answer(database, task_id, datetime.now(UTC))
    row = database.execute("SELECT v.reference_text,v.id FROM task t JOIN question_version v "
                           "ON v.id=t.question_version_id WHERE t.id=?", (task_id,)).fetchone()
    resource = database.execute("SELECT materials_json FROM version_resources WHERE version_id=?", (row["id"],)).fetchone()
    materials = json.loads(resource[0]) if resource else []
    return {"attempt_id": attempt_id, "answer_exposed": True, "reference_text": row["reference_text"],
            'reference_correction': get_correction(database, row['id']), 'reference_verification': verification(database, row['id']),
            "materials": [item for item in materials
                          if isinstance(item, dict) and item.get("role") == "reference"]}


def _verified_material_path(request: Request, item: dict) -> Path:
    root = Path(request.app.state.database_path).parent / 'media'
    path = (root / item['path']).resolve()
    if path.parent != root.resolve() or not path.is_file():
        raise HTTPException(404, 'archived material is missing')
    if item.get('kind') in {'media', 'sheet'} and not archived_bytes_match(path, item.get('sha256')):
        raise HTTPException(409, '冻结素材与保存记录不一致。请重新对齐当前来源；若旧版本仍缺失，请核对学习备份。')
    return path


@router.get("/tasks/{task_id}/materials/{block_id}")
def task_material(task_id: str, block_id: str, request: Request, database: Database):
    row = database.execute("SELECT r.materials_json FROM task t JOIN version_resources r "
                           "ON r.version_id=t.question_version_id WHERE t.id=?", (task_id,)).fetchone()
    items = json.loads(row[0]) if row else []
    item = next((item for item in material_closure(items)
                 if item.get("block_id") == block_id and item.get("status") == "complete"
                 and (item.get('kind') in {'media', 'sheet'}
                      or (not item.get('kind') and item.get('path')))), None)
    if item is None:
        raise HTTPException(404, "material not found")
    if item["role"] == "reference" and not database.execute(
        "SELECT 1 FROM attempt WHERE task_id=? AND answer_exposed_at IS NOT NULL", (task_id,),
    ).fetchone():
        raise HTTPException(403, "open the reference first")
    path = _verified_material_path(request, item)
    if item["role"] == "reference":
        # A saved media URL is not a permanent authorization. Record every
        # successful answer-bearing fetch before returning the bytes.
        expose_answer(database, task_id, datetime.now(UTC))
    return FileResponse(path, headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})


def _version_resource(database, question_id: str, version_id: str):
    row = database.execute(
        'SELECT r.materials_json FROM question_version v '
        'LEFT JOIN version_resources r ON r.version_id=v.id '
        'WHERE v.id=? AND v.question_id=?',
        (version_id, question_id),
    ).fetchone()
    if row is None:
        raise HTTPException(404, '题目版本不存在')
    return json.loads(row[0]) if row[0] else []


@router.get('/questions/{question_id}/versions/{version_id}/prompt-materials')
def question_prompt_materials(question_id: str, version_id: str, database: Database):
    """Prompt structure is safe to load without exposing the saved answer."""
    return {'materials': materials_for_role(
        _version_resource(database, question_id, version_id), 'prompt'
    )}


@router.get('/questions/{question_id}/versions/{version_id}/materials/{block_id}')
def question_version_material(question_id: str, version_id: str, block_id: str,
                              request: Request, database: Database):
    items = _version_resource(database, question_id, version_id)
    item = next((value for value in material_closure(items)
                 if value.get('block_id') == block_id and value.get('status') == 'complete'
                 and value.get('role') in {'prompt', 'reference'}
                 and (value.get('kind') in {'media', 'sheet'}
                      or (not value.get('kind') and value.get('path')))), None)
    if item is None:
        raise HTTPException(404, 'material not found')
    if item.get('role') == 'reference' and not database.execute(
        'SELECT 1 FROM question_exposure WHERE question_id=?', (question_id,)
    ).fetchone():
        raise HTTPException(403, 'open the reference first')
    path = _verified_material_path(request, item)
    if item.get('role') == 'reference':
        database.execute('INSERT OR IGNORE INTO question_exposure VALUES (?,?)',
                         (question_id, datetime.now(UTC).isoformat()))
        database.commit()
    return FileResponse(path, headers={'Cache-Control': 'no-store',
                                       'X-Content-Type-Options': 'nosniff'})


@router.post("/tasks/{task_id}/code-submit")
def submit_code_answer(
    task_id: str,
    body: CodeSubmissionRequest,
    idempotency_key: RequestKey,
    database: Database,
):
    submission = Submission(
        task_id=task_id,
        request_key=idempotency_key,
        submitted_at=datetime.now(UTC),
        entry_mode=body.entry_mode,
        code_self_result=body.code_self_result,
        answer_text=body.answer_text,
        note=body.note,
        mastery_level=body.mastery_level,
        review_choice=body.review_choice,
        expected_review_round_id=body.expected_review_round_id,
    )
    return submit_code(database, submission)


@router.post("/tasks/{task_id}/theory-submit")
def submit_theory_answer(
    task_id: str,
    body: TheorySubmissionRequest,
    idempotency_key: RequestKey,
    database: Database,
):
    submission = Submission(
        task_id=task_id,
        request_key=idempotency_key,
        submitted_at=datetime.now(UTC),
        entry_mode=body.entry_mode,
        answer_text=body.answer_text,
        note=body.note,
        mastery_level=body.mastery_level,
    )
    return submit_theory(database, submission)


@router.post('/tasks/{task_id}/unable-submit')
def submit_unable_answer(task_id: str, body: UnableSubmissionRequest,
                         idempotency_key: RequestKey, database: Database):
    return submit_unable(database, Submission(
        task_id=task_id,
        request_key=idempotency_key,
        submitted_at=datetime.now(UTC),
        entry_mode=body.entry_mode,
        note=body.note,
        mastery_level=body.mastery_level,
        review_choice=body.review_choice,
        expected_review_round_id=body.expected_review_round_id,
    ))


@router.put('/tasks/{task_id}/mastery')
def update_mastery(task_id: str, body: MasteryRequest,
                   idempotency_key: RequestKey, database: Database):
    return set_mastery_level(database, task_id, body.mastery_level,
                             idempotency_key, body.expected_mastery_id)


@router.post("/questions/{question_id}/review")
def enter_question_review(
    question_id: str,
    body: ReviewRequest,
    database: Database,
    idempotency_key: Annotated[str | None, Header(alias='Idempotency-Key')] = None,
):
    version_id = None
    if body.task_id:
        task = database.execute('SELECT question_version_id FROM task WHERE id=? AND question_id=?',
                                (body.task_id, question_id)).fetchone()
        if not task:
            raise HTTPException(409, '题目与任务不匹配')
        version_id = task[0]
    round_id = add_question_to_review(database, question_id, body.entered_by, datetime.now(UTC),
                                    version_id, body.review_choice, body.expected_review_round_id,
                                    idempotency_key, body.task_id, body.happened_at.isoformat())
    return {"review_round_id": round_id}
