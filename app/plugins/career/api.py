"""Explicit manual-card writes, immutable snapshots and optional original storage."""
import sqlite3
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field

from app.core.assets import MAX_ASSET_BYTES
from app.plugins.career.attachments import (
    attachment_receipt,
    registered_original,
    store_default,
    store_upload,
)
from app.plugins.career.profiles import (
    activate_resume,
    archive_experience,
    confirm_experiences,
    profile_metadata,
    read_confirmed_context,
    save_experience,
)
from app.storage.dependencies import get_readonly_database, get_write_database

router=APIRouter(prefix='/api/career')
ReadDatabase=Annotated[sqlite3.Connection,Depends(get_readonly_database)]
WriteDatabase=Annotated[sqlite3.Connection,Depends(get_write_database)]
RequestKey=Annotated[str,Header(alias='Idempotency-Key',min_length=1,max_length=200)]


class StrictRequest(BaseModel):
    model_config=ConfigDict(extra='forbid')


class ExperienceValues(StrictRequest):
    kind: Literal['project','internship','custom']
    section_label: str=Field(default='',max_length=40)
    title: str=Field(min_length=1,max_length=200)
    organization: str=Field(default='',max_length=200)
    role: str=Field(default='',max_length=200)
    period: str=Field(default='',max_length=100)
    content: str=Field(min_length=1,max_length=20000)
    sort_order: int=Field(default=0,ge=-1000000,le=1000000)


class ExperienceUpdate(ExperienceValues):
    expected_revision: int=Field(ge=1)


class ProfileRevision(StrictRequest):
    expected_revision: int=Field(ge=0)


class SnapshotRequest(ProfileRevision):
    expected_experience_hash: str=Field(pattern=r'^[0-9a-f]{64}$')


class ArchiveRequest(StrictRequest):
    expected_revision: int=Field(ge=1)
    archived: bool


@router.get('')
def metadata(database: ReadDatabase,response: Response,page: int=Query(1,ge=1),archive_page: int=Query(1,ge=1)):
    response.headers['Cache-Control']='no-store'
    database.execute('BEGIN')
    return profile_metadata(database,page=page,archive_page=archive_page)


@router.post('/experiences')
def create(values: ExperienceValues,database: WriteDatabase,idempotency_key: RequestKey):
    return save_experience(database,values.model_dump(),idempotency_key)


@router.patch('/experiences/{experience_id}')
def update(experience_id: str,values: ExperienceUpdate,database: WriteDatabase,idempotency_key: RequestKey):
    return save_experience(database,values.model_dump(exclude={'expected_revision'}),idempotency_key,
                           experience_id=experience_id,expected_revision=values.expected_revision)


@router.post('/experiences/{experience_id}/archive')
def archive(experience_id: str,values: ArchiveRequest,database: WriteDatabase,idempotency_key: RequestKey):
    return archive_experience(database,experience_id,values.expected_revision,values.archived,idempotency_key)


@router.post('/resumes')
def confirm(values: SnapshotRequest,database: WriteDatabase,idempotency_key: RequestKey):
    return confirm_experiences(database,values.expected_revision,values.expected_experience_hash,idempotency_key)


@router.get('/resumes/{version_id}')
def version(version_id: str,database: ReadDatabase,response: Response):
    response.headers['Cache-Control']='no-store'
    return read_confirmed_context(database,version_id)


@router.post('/resumes/{version_id}/activate')
def activate(version_id: str,values: ProfileRevision,database: WriteDatabase,idempotency_key: RequestKey):
    return activate_resume(database,version_id,values.expected_revision,idempotency_key)


@router.post('/resume-file/default')
def default_file(values: ProfileRevision,database: WriteDatabase,idempotency_key: RequestKey):
    return store_default(database,values.expected_revision,idempotency_key)


@router.post('/resume-file/upload')
async def upload(request: Request,database: WriteDatabase,idempotency_key: RequestKey,
                 sha256: Annotated[str,Header(alias='X-File-SHA256',pattern=r'^[0-9a-f]{64}$')],
                 filename: str=Query(min_length=1,max_length=200),expected_revision: int=Query(ge=0)):
    # Stream raw PDF bytes; do not spool an unbounded multipart upload before checking size.
    content=bytearray()
    async for chunk in request.stream():
        if len(content)+len(chunk)>MAX_ASSET_BYTES:
            raise HTTPException(413,'原件必须在20MiB以内；经历卡片仍可使用。')
        content.extend(chunk)
    return store_upload(database,bytes(content),filename,expected_revision,idempotency_key,sha256)


@router.get('/resume-file/requests/{request_key}')
def file_receipt(request_key: str,database: ReadDatabase,response: Response):
    response.headers['Cache-Control']='no-store'
    result=attachment_receipt(database,request_key)
    if result is None:
        raise HTTPException(404,'还没有这次存档的回执；可选择原文件重试。')
    return result


@router.get('/resume-file')
def original(database: ReadDatabase):
    path,name=registered_original(database)
    return FileResponse(path,media_type='application/pdf',filename=name,
                        headers={'Cache-Control':'no-store','X-Content-Type-Options':'nosniff'})
