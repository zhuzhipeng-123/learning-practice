import json
from datetime import UTC, datetime
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse

from app.learning.materials import archived_bytes_match, material_closure, materials_for_role
from app.learning.practice import (
    expose_answer,
)
from app.routes.dependencies import Database

router = APIRouter(prefix="/api")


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
