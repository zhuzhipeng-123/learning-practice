import json
import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from threading import Event, Lock, Thread
from time import monotonic

from app.adapters.agnes import AgnesError, AgnesRateLimitError
from app.core.model_json import ModelJSONError
from app.core.plugin_runtime import (
    assert_execution_available,
    assert_purpose_available,
    remember_execution,
)
from app.learning.evaluations import (
    EvaluationValidationError,
)
from app.storage.ids import new_id
from app.storage.transactions import transaction

LEASE_DURATION = timedelta(minutes=5)
JOB_EXECUTION_BUDGET = timedelta(minutes=60)
HEARTBEAT_INTERVAL_SECONDS = 30
_deadline_lock = Lock()
_monotonic_deadlines = {}


class ModelJobError(RuntimeError):
    """A model job is busy, invalid, or failed; its saved answer remains intact."""

    def __init__(self, message, retry_at=None, *, in_progress=False):
        super().__init__(message)
        self.retry_at = retry_at
        self.in_progress = in_progress


def create_job(connection, job_id, business_key, purpose, now):
    """Persist declared ownership even if the optional workflow is disabled."""
    from app.core.ownership import purpose_owner
    owner = purpose_owner(connection, purpose)
    connection.execute('INSERT INTO model_job(id,business_key,purpose,status,retry_count,created_at,updated_at,owner_plugin_id) '
                       "VALUES (?,?,?,'pending',0,?,?,?)", (job_id, business_key, purpose, now, now, owner))


def remember_provider_cooldown(connection, provider, retry_at):
    connection.execute(
        "INSERT INTO provider_cooldown VALUES (?,?) ON CONFLICT(provider) "
        "DO UPDATE SET retry_at=MAX(retry_at,excluded.retry_at)", (provider, retry_at.isoformat()),
    )


def fail_job(connection, job_id, execution_id, error):
    assert_execution_available(connection, execution_id)
    safe = str(error) if isinstance(error, (AgnesError, EvaluationValidationError, ModelJobError, ModelJSONError)) else '模型请求未完成，请按原设置重试；若反复失败，请检查模型服务或稍后再试。'
    retry_at = error.retry_at if isinstance(error, (AgnesRateLimitError, ModelJobError)) else None
    if retry_at:
        safe += f"；请在 {retry_at.astimezone().strftime('%Y-%m-%d %H:%M:%S %Z')} 后重试"
    with transaction(connection):
        changed = connection.execute(
            "UPDATE model_job SET status='failed',retry_count=retry_count+1,error=?,updated_at=?,next_retry_at=? "
            "WHERE id=? AND status='running' AND EXISTS(SELECT 1 FROM model_job_execution x "
            "WHERE x.job_id=model_job.id AND x.execution_id=?)",
            (safe, datetime.now(UTC).isoformat(), retry_at.isoformat() if retry_at else None, job_id, execution_id),
        ).rowcount
        if changed and retry_at:
            request = connection.execute("SELECT config_json FROM model_request WHERE job_id=?", (job_id,)).fetchone()
            provider = json.loads(request[0])["provider"]
            remember_provider_cooldown(connection, provider, retry_at)
    return ModelJobError(safe, retry_at, in_progress=getattr(error, 'in_progress', False))


def _claim_job(connection: sqlite3.Connection, job_id: str, context_loader=None, *, expected_token=None) -> dict:
    now = datetime.now(UTC)
    cutoff = (now - LEASE_DURATION).isoformat()
    with transaction(connection):
        job = connection.execute("SELECT * FROM model_job WHERE id=?", (job_id,)).fetchone()
        if job is None:
            raise ModelJobError("evaluation job was not found")
        if expected_token is not None:
            from app.core.plugin_runtime import require_plugin
            require_plugin(connection, job['owner_plugin_id'], expected_token=expected_token)
        if job["status"] == "complete":
            return {"result_id": job["result_id"]}
        owner = assert_purpose_available(connection, job['purpose'])
        if job['owner_plugin_id'] != owner:
            raise ModelJobError('模型任务归属不一致，未恢复执行；原请求保留')
        execution = connection.execute("SELECT * FROM model_job_execution WHERE job_id=?", (job_id,)).fetchone()
        if job["status"] == "running":
            live_execution = execution and execution["lease_expires_at"] > now.isoformat() and execution["deadline_at"] > now.isoformat()
            legacy_execution = execution is None and job["updated_at"] > cutoff
            if live_execution or legacy_execution:
                raise ModelJobError("请求仍在处理中，请稍后恢复同一请求。", in_progress=True)
        from app.core.plugin_runtime import model_task
        handler = model_task(connection, job['purpose'])
        if hasattr(handler, 'ensure_available'):
            handler.ensure_available(connection)
        context = (context_loader or handler.load_job)(connection, job_id)
        provider = json.loads(context["request"]["config_json"])["provider"]
        cooldown = connection.execute("SELECT retry_at FROM provider_cooldown WHERE provider=?", (provider,)).fetchone()
        if cooldown and datetime.fromisoformat(cooldown[0]) > now and not hasattr(handler, "complete_with_cooldown"):
            deadline = datetime.fromisoformat(cooldown[0])
            raise ModelJobError(f"{provider} 正在限流，请在 {deadline.astimezone().strftime('%Y-%m-%d %H:%M:%S %Z')} 后重试", deadline)
        context["execution_id"] = new_id("execution")
        remember_execution(connection, job['purpose'], context['execution_id'])
        context["claimed_at"] = now.isoformat()
        deadline = now + JOB_EXECUTION_BUDGET
        if hasattr(handler, 'execution_deadline'):
            deadline = min(deadline, handler.execution_deadline(connection, context["request"]))
        lease_expires = min(now + LEASE_DURATION, deadline)
        connection.execute(
            "INSERT INTO model_job_execution VALUES (?,?,?,?,?,?) ON CONFLICT(job_id) DO UPDATE SET "
            "execution_id=excluded.execution_id,started_at=excluded.started_at,heartbeat_at=excluded.heartbeat_at,"
            "lease_expires_at=excluded.lease_expires_at,deadline_at=excluded.deadline_at",
            (job_id, context["execution_id"], now.isoformat(), now.isoformat(),
             lease_expires.isoformat(), deadline.isoformat()),
        )
        with _deadline_lock:
            _monotonic_deadlines[context["execution_id"]] = monotonic() + (deadline - now).total_seconds()
        connection.execute(
            "UPDATE model_job SET status='running',updated_at=?,error=NULL,next_retry_at=NULL WHERE id=?",
            (context["claimed_at"], job_id),
        )
        return context


def assert_job_owner(connection, job_id, execution_id):
    assert_execution_available(connection, execution_id)
    job = connection.execute('SELECT purpose,owner_plugin_id FROM model_job WHERE id=?', (job_id,)).fetchone()
    if job and assert_purpose_available(connection, job['purpose']) != job['owner_plugin_id']:
        raise ModelJobError('模型任务归属不一致，迟到结果没有采用')
    if not _within_monotonic_budget(execution_id):
        raise ModelJobError("模型任务已超过本次总预算，迟到结果未写入")
    owner = connection.execute(
        "SELECT 1 FROM model_job j JOIN model_job_execution x ON x.job_id=j.id "
        "WHERE j.id=? AND j.status='running' AND x.execution_id=? AND x.deadline_at>?",
        (job_id, execution_id, datetime.now(UTC).isoformat()),
    ).fetchone()
    if owner is None:
        raise ModelJobError("请求执行权已转移，迟到结果未写入")


def load_model_request_owned(connection, job_id, execution_id):
    assert_job_owner(connection, job_id, execution_id)
    row = connection.execute("SELECT * FROM model_request WHERE job_id=?", (job_id,)).fetchone()
    if row is None:
        raise ModelJobError("模型请求快照不存在")
    return dict(row)


def update_model_request_owned(connection, job_id, execution_id, **values):
    assert_job_owner(connection, job_id, execution_id)
    allowed = {"config_json", "response_text", "response_model"}
    if not values or not set(values) <= allowed:
        raise ValueError("unsupported model request update")
    if not _within_monotonic_budget(execution_id):
        raise ModelJobError("模型任务已超过本次总预算，迟到的中间结果未写入")
    assignments = ",".join(f"{name}=?" for name in values)
    changed = connection.execute(
        f"UPDATE model_request SET {assignments} WHERE job_id=? AND EXISTS("
        "SELECT 1 FROM model_job j JOIN model_job_execution x ON x.job_id=j.id "
        "WHERE j.id=model_request.job_id AND j.status='running' AND x.execution_id=? "
        "AND x.deadline_at>?)",
        (*values.values(), job_id, execution_id, datetime.now(UTC).isoformat()),
    ).rowcount
    if not changed:
        raise ModelJobError("请求执行权已转移，迟到的中间结果未写入")


def renew_job_lease(connection, job_id, execution_id, now=None):
    try:
        assert_execution_available(connection, execution_id)
    except RuntimeError:
        return False
    now = now or datetime.now(UTC)
    if not _within_monotonic_budget(execution_id):
        return False
    row = connection.execute(
        "SELECT deadline_at FROM model_job_execution WHERE job_id=? AND execution_id=?",
        (job_id, execution_id),
    ).fetchone()
    if row is None or datetime.fromisoformat(row["deadline_at"]) <= now:
        return False
    deadline = datetime.fromisoformat(row["deadline_at"])
    lease_expires = min(now + LEASE_DURATION, deadline)
    with transaction(connection):
        return bool(connection.execute(
            "UPDATE model_job_execution SET heartbeat_at=?,lease_expires_at=? WHERE job_id=? "
            "AND execution_id=? AND EXISTS(SELECT 1 FROM model_job j WHERE j.id=? AND j.status='running')",
            (now.isoformat(), lease_expires.isoformat(), job_id, execution_id, job_id),
        ).rowcount)


@contextmanager
def job_lease_heartbeat(connection, job_id, execution_id):
    location = connection.execute("PRAGMA database_list").fetchone()[2]
    stop = Event()

    def maintain():
        while not stop.wait(HEARTBEAT_INTERVAL_SECONDS):
            heartbeat_connection = None
            try:
                from app.storage.database import connect_database
                heartbeat_connection = connect_database(location)
                if not renew_job_lease(heartbeat_connection, job_id, execution_id):
                    return
            except sqlite3.Error:
                continue
            finally:
                if heartbeat_connection is not None:
                    heartbeat_connection.close()

    worker = None
    if location:
        worker = Thread(target=maintain, name=f"model-heartbeat-{job_id[-8:]}", daemon=True)
        worker.start()
    try:
        yield
    finally:
        stop.set()
        if worker is not None:
            worker.join(timeout=1)
        with _deadline_lock:
            _monotonic_deadlines.pop(execution_id, None)


def _within_monotonic_budget(execution_id):
    with _deadline_lock:
        deadline = _monotonic_deadlines.get(execution_id)
    return deadline is None or monotonic() < deadline
