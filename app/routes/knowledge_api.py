from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.core.idempotency import IdempotencyConflictError
from app.routes.dependencies import Database, OptionalRequestKey, RequestKey

router = APIRouter(prefix="/api")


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
                 idempotency_key: OptionalRequestKey = None):
    from app.services.classic import set_classic
    try:
        return set_classic(database, question_id, body.is_classic,
                           body.expected_is_classic, idempotency_key)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except (ValueError, IdempotencyConflictError) as error:
        raise HTTPException(409, str(error)) from error
