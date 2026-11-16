from datetime import UTC, datetime
from pathlib import Path
from threading import Lock
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse

from app.core.backup_status import (
    archive_identity,
    backup_status,
    latest_archive,
    record_verification,
)
from app.core.exports import ExportError, export_learning_data, verify_export
from app.routes.dependencies import Database, OptionalRequestKey, ReadDatabase

router = APIRouter(prefix="/api")
_EXPORT_LOCK = Lock()


@router.post("/exports", response_class=FileResponse)
def create_export(request: Request, database: Database,
                  idempotency_key: OptionalRequestKey = None):
    root = Path(request.app.state.database_path).parent
    key = None
    if idempotency_key is not None:
        try:
            key = UUID(idempotency_key).hex
        except ValueError as error:
            raise HTTPException(422, '备份请求标识无效，请重新发起下载') from error
    with _EXPORT_LOCK:
        previous = sorted((root / 'backups').glob(f'learning-export-*-req-{key}.zip')) if key else []
        if previous:
            destination = previous[-1]
            try:
                verify_export(destination, root / 'restore-check')
            except ExportError as error:
                raise HTTPException(409, '上次备份未通过核验，请重新下载：' + str(error)) from error
        else:
            suffix = f'req-{key}' if key else uuid4().hex
            destination = root / 'backups' / f'learning-export-{datetime.now(UTC):%Y%m%d%H%M%S}-{suffix}.zip'
            try:
                export_learning_data(database, destination, root / 'media')
            except ExportError as error:
                raise HTTPException(409, str(error)) from error
    return FileResponse(destination, filename="learning-export.zip")


@router.get('/exports/status')
def local_backup_status(request: Request, database: ReadDatabase):
    database.execute('BEGIN')
    return backup_status(database, Path(request.app.state.database_path).parent)


@router.post("/exports/verify")
def verify_latest_export(request: Request, database: Database):
    del database
    root = Path(request.app.state.database_path).parent
    with _EXPORT_LOCK:
        archive = latest_archive(root)
        if archive is None:
            raise HTTPException(404, "请先导出学习数据")
        try:
            identity = archive_identity(archive)
            verified = verify_export(archive, root / "restore-check")
            record_verification(archive, identity)
            return verified
        except ExportError as error:
            raise HTTPException(409, str(error)) from error
