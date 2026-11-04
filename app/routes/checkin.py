import sqlite3
import subprocess
from datetime import date
from threading import Lock
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, Field, StrictInt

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
from app.storage.dependencies import get_readonly_database, get_write_database

router = APIRouter()
_reminder_lock = Lock()


class ReminderRequest(BaseModel):
    time: str = Field(pattern=r'^([01][0-9]|2[0-3]):[0-5][0-9]$')
    expected_revision: StrictInt = Field(ge=0)


def apply_reminder(connection):
    # Serialize OS updates; an old receipt always applies the latest desired time.
    with _reminder_lock:
        current = read_reminder(connection)
        try:
            result = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
                                     '-File', str(PROJECT_ROOT/'scripts/checkin-reminder.ps1'), '-Action', 'Install',
                                     '-Time', current['time']], capture_output=True, timeout=30, check=False)
            if result.returncode:
                log = PROJECT_ROOT/'.runtime/checkin-reminder-error.log'
                log.parent.mkdir(exist_ok=True)
                with log.open('ab') as output:
                    output.write(result.stderr[-8000:] + b'\n')
            return {**current, 'scheduled': result.returncode == 0}
        except (OSError, subprocess.TimeoutExpired):
            return {**current, 'scheduled': False}


@router.put('/api/checkin-reminder')
def reminder(body: ReminderRequest, database: Annotated[sqlite3.Connection, Depends(get_write_database)],
             key: Annotated[str, Header(alias='Idempotency-Key', min_length=1, max_length=200)]):
    try:
        save_reminder(database, body.time, body.expected_revision, key)
        return apply_reminder(database)
    except (ValueError, IdempotencyConflictError) as error:
        raise HTTPException(409, str(error)) from error


class CheckinRequest(BaseModel):
    exercise: StrictInt = Field(ge=0, le=10)
    study: StrictInt = Field(ge=0, le=10)
    life: StrictInt = Field(ge=0, le=10)
    enjoyment: StrictInt = Field(ge=0, le=10)
    note: str = Field(default='', max_length=4000)
    expected_revision: StrictInt = Field(ge=0)


@router.put('/api/checkins/{day}')
def save(day: date, body: CheckinRequest, database: Annotated[sqlite3.Connection, Depends(get_write_database)],
         key: Annotated[str, Header(alias='Idempotency-Key', min_length=1, max_length=200)]):
    try:
        return save_checkin(database, day, {k: getattr(body, k) for k in FIELDS}, body.note, body.expected_revision, key)
    except (ValueError, UnicodeError, IdempotencyConflictError) as error:
        raise HTTPException(409, str(error)) from error


def configure_checkin(templates):
    @router.get('/daily-checkin')
    def page(request: Request, database: Annotated[sqlite3.Connection, Depends(get_readonly_database)], day: date | None = None):
        day = day or local_today()
        return templates.TemplateResponse(request=request, name='checkin.html', context=page_context(
            request, day=day, rating=read_checkin(database, day), history=recent_checkins(database), reminder=read_reminder(database), fields=zip(FIELDS, LABELS, strict=True)),
            headers={'Cache-Control': 'no-store'})
    return router
