"""Run a bounded background pool after the original task allocation commits."""
import json
import logging
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from threading import RLock

from app.config import theory_design_enabled
from app.core.model_jobs import ModelJobError
from app.core.plugin_runtime import (
    PluginUnavailable,
    database_key,
    execute_model,
    require_plugin,
    runtime_token,
)
from app.learning.theory_design_timing import TIMEOUT_CODE, TIMEOUT_MESSAGE, design_wait_ms
from app.plugins.assessment.theory_design_execution import DesignRejected, design_row
from app.plugins.assessment.theory_design_generation import publish_design
from app.plugins.assessment.theory_design_prompts import GENERATION_PURPOSE
from app.storage.database import connect_database
from app.storage.transactions import transaction

RUNNABLE = {'queued', 'running', 'failed', 'interrupted', 'cancelled'}
MAX_SCHEDULED_DESIGNS = 12
_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix='theory-design')
_lock = RLock()
_scheduled = {}


def _failed_state(connection, design_id, token, error):
    with transaction(connection):
        row = design_row(connection, design_id)
        if runtime_token(connection) != token or not row or row['status'] not in RUNNABLE:
            return row['status'] if row else None
        if row['task_status'] != 'pending' or row['started']:
            status, code, message = 'cancelled', 'task_changed', '原任务状态已变化，保留当时的问法'
        elif design_wait_ms(row) == 0:
            status, code, message = 'failed', TIMEOUT_CODE, TIMEOUT_MESSAGE
        elif row['job_status'] == 'running' or getattr(error, 'in_progress', False):
            return row['status']
        elif getattr(error, 'retry_at', None):
            status, code, message = 'failed', 'rate_limited', '模型服务暂时限流，稍后可按原请求重试'
        else:
            status, code, message = 'failed', 'model_failed', '模型整理暂未完成，可按原请求重试'
        connection.execute(
            'UPDATE theory_task_design SET status=?,error_code=?,error_message=?,updated_at=? WHERE id=?',
            (status, code, message, datetime.now(UTC).isoformat(), design_id),
        )
        return status


def _recover_completed(connection, design_id, token):
    with transaction(connection):
        require_plugin(connection, 'assessment', expected_token=token)
        row = design_row(connection, design_id)
        if row['status'] not in RUNNABLE:
            return row['status']
        if row['result_id'] != design_id:
            raise DesignRejected('完成结果与整理任务不一致')
        saved = connection.execute(
            'SELECT r.input_json,r.response_text,x.execution_id FROM model_request r '
            'JOIN model_job_execution x ON x.job_id=r.job_id WHERE r.job_id=?',
            (row['generation_job_id'],),
        ).fetchone()
        if not saved:
            raise DesignRejected('完成结果缺少原请求或核对证据')
        publish_design(connection, json.loads(saved[0]), saved[1], saved[2])
        return design_row(connection, design_id)['status']


def run_design(connection, design_id, *, expected_runtime=None):
    """Run or recover one persisted intent using a worker-owned connection."""
    if connection.in_transaction:
        raise RuntimeError('题意整理必须在分配事务提交后执行')
    token = expected_runtime if expected_runtime is not None else runtime_token(connection)
    require_plugin(connection, 'assessment', expected_token=token)
    row = design_row(connection, design_id)
    if not row or row['status'] not in RUNNABLE or not row['generation_job_id']:
        return row['status'] if row else None
    if row['task_status'] != 'pending' or row['started']:
        return _failed_state(connection, design_id, token, None)
    try:
        if row['job_status'] != 'complete':
            execute_model(connection, GENERATION_PURPOSE, design_id, design_id, expected_runtime=token)
        return _recover_completed(connection, design_id, token)
    except (ModelJobError, PluginUnavailable) as error:
        return _failed_state(connection, design_id, token, error)


def _run_path(path, design_id, token):
    with closing(connect_database(Path(path))) as connection:
        try:
            row = design_row(connection, design_id)
            if theory_design_enabled() and row and row['status'] == 'queued':
                return run_design(connection, design_id, expected_runtime=token)
            return None
        except PluginUnavailable:
            # A worker admitted by an old runtime cannot dispatch in the replacement.
            return None


def _forget(key, future):
    with _lock:
        if _scheduled.get(key) is future:
            _scheduled.pop(key, None)
    if not future.cancelled() and (error := future.exception()) is not None:
        logging.getLogger(__name__).error('Theory design worker failed for %s', key[-1], exc_info=error)


def schedule_design(connection, design_id):
    """Return the existing or new future. A full queue preserves the durable intent."""
    if connection.in_transaction:
        raise RuntimeError('题意整理必须在分配事务提交后派发')
    token = runtime_token(connection)
    require_plugin(connection, 'assessment', expected_token=token)
    if not theory_design_enabled():
        return None
    path = database_key(connection)
    key = path, token, design_id
    with _lock:
        active = _scheduled.get(key)
        if active is not None:
            if not active.done():
                return active
            _scheduled.pop(key, None)
        row = design_row(connection, design_id)
        if not row or row['status'] != 'queued' or not row['generation_job_id']:
            return None
        if len(_scheduled) < MAX_SCHEDULED_DESIGNS:
            if row['error_code'] in {'queue_full', 'dispatch_failed'}:
                with transaction(connection):
                    connection.execute(
                        'UPDATE theory_task_design SET error_code=NULL,error_message=NULL '
                        "WHERE id=? AND status='queued'", (design_id,),
                    )
            future = _pool.submit(_run_path, path, design_id, token)
            _scheduled[key] = future
            future.add_done_callback(lambda done: _forget(key, done))
            return future
        with transaction(connection):
            connection.execute(
                "UPDATE theory_task_design SET error_code='queue_full',error_message='整理队列暂满，可按原请求继续' "
                "WHERE id=? AND status='queued'", (design_id,),
            )
    return None
