import json
import os
import subprocess
from datetime import date
from threading import Lock

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, StrictBool, StrictInt
from pydantic.json_schema import SkipJsonSchema

from app.config import PROJECT_ROOT
from app.core.idempotency import IdempotencyConflictError
from app.core.pages import page_context
from app.learning.checkin import (
    FIELDS,
    LABELS,
    read_checkin,
    read_reminder,
    recent_checkins,
    save_checkin,
    save_reminder,
)
from app.learning.learning_clock import local_today
from app.routes.dependencies import BoundedRequestKey, ReadDatabase, WriteDatabase

router = APIRouter()
_reminder_lock = Lock()


class ReminderRequest(BaseModel):
    time: str = Field(pattern=r'^([01][0-9]|2[0-3]):[0-5][0-9]$')
    expected_revision: StrictInt = Field(ge=0)


class ReminderStateRequest(BaseModel):
    enabled: StrictBool


def run_reminder(action, *arguments, timeout=30, check=False):
    return subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
                           '-File', str(PROJECT_ROOT/'scripts/checkin-reminder.ps1'), '-Action', action,
                           *arguments], capture_output=True, timeout=timeout, check=check)


def apply_reminder(connection):
    # Serialize OS updates; an old receipt always applies the latest desired time.
    with _reminder_lock:
        current = read_reminder(connection)
        try:
            result = run_reminder('Install', '-Time', current['time'])
            if result.returncode:
                log = PROJECT_ROOT/'.runtime/checkin-reminder-error.log'
                log.parent.mkdir(exist_ok=True)
                with log.open('ab') as output:
                    output.write(result.stderr[-8000:] + b'\n')
            return {**current, 'scheduled': result.returncode == 0}
        except (OSError, subprocess.TimeoutExpired):
            return {**current, 'scheduled': False}


def inspect_reminder(expected_time):
    if os.name != 'nt':
        return {'state': 'unsupported'}
    try:
        result = run_reminder('Inspect', timeout=8, check=True)
        status = json.loads(result.stdout)
        if status['state'] == 'enabled' and status['time'] != expected_time:
            return {**status, 'state': 'mismatch', 'enabled': True}
        return status
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        return {'state': 'unknown'}


@router.get('/api/checkin-reminder/status')
def checkin_reminder_status(database: ReadDatabase):
    return inspect_reminder(read_reminder(database)['time'])


@router.put('/api/checkin-reminder/status')
def set_checkin_reminder_status(body: ReminderStateRequest, database: ReadDatabase):
    if os.name != 'nt':
        raise HTTPException(409, '当前系统不支持 Windows 提醒')
    with _reminder_lock:
        expected_time = read_reminder(database)['time']
        status = inspect_reminder(expected_time)
        if status['state'] == 'unknown':
            raise HTTPException(503, '暂时无法读取 Windows 提醒状态')
        if status['state'] == 'mismatch' and not status.get('enabled'):
            raise HTTPException(409, 'Windows 提醒与本项目不匹配，未修改')
        desired = 'enabled' if body.enabled else 'disabled'
        if status['state'] == desired or (not body.enabled and status['state'] == 'missing'):
            return status
        try:
            run_reminder('Enable' if body.enabled else 'Disable', '-Time', expected_time, check=True)
        except (OSError, subprocess.SubprocessError) as error:
            raise HTTPException(503, 'Windows 提醒未能切换，请重试') from error
        status = inspect_reminder(expected_time)
        if status['state'] != desired:
            raise HTTPException(503, '暂时无法确认 Windows 提醒已切换')
        return status


@router.put('/api/checkin-reminder')
def reminder(body: ReminderRequest, database: WriteDatabase,
             key: BoundedRequestKey):
    try:
        save_reminder(database, body.time, body.expected_revision, key)
        return apply_reminder(database)
    except (ValueError, IdempotencyConflictError) as error:
        raise HTTPException(409, str(error)) from error


class CheckinRequest(BaseModel):
    exercise: StrictInt = Field(ge=0, le=10)
    study: StrictInt = Field(ge=0, le=10)
    life: StrictInt = Field(ge=0, le=10)
    # Accept saved request bodies from browser tabs opened before the change.
    enjoyment: SkipJsonSchema[StrictInt | None] = Field(default=None, ge=0, le=10)
    note: str = Field(default='', max_length=4000)
    expected_revision: StrictInt = Field(ge=0)


@router.put('/api/checkins/{day}')
def save(day: date, body: CheckinRequest, database: WriteDatabase,
         key: BoundedRequestKey):
    scores = {field: getattr(body, field) for field in FIELDS}
    if body.enjoyment is not None:
        scores['enjoyment'] = body.enjoyment
    try:
        return save_checkin(database, day, scores, body.note, body.expected_revision, key)
    except (ValueError, IdempotencyConflictError) as error:
        raise HTTPException(409, str(error)) from error


def configure_checkin(templates):
    @router.get('/daily-checkin')
    def page(request: Request, database: ReadDatabase, day: date | None = None):
        day = day or local_today()
        return templates.TemplateResponse(request=request, name='checkin.html', context=page_context(
            request, day=day, rating=read_checkin(database, day), history=recent_checkins(database), reminder=read_reminder(database), fields=tuple(zip(FIELDS, LABELS, strict=True))),
            headers={'Cache-Control': 'no-store'})
    return router
