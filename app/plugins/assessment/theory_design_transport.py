"""Pace background theory calls and recover one rejected request in place."""
from contextlib import nullcontext
from datetime import UTC, datetime
from threading import BoundedSemaphore, Lock
from time import monotonic, sleep

from app.adapters.agnes import AgnesClient, AgnesConnectionError, AgnesRateLimitError
from app.core.model_jobs import ModelJobError, remember_provider_cooldown
from app.core.model_json import complete_json
from app.learning.theory_design_timing import design_deadline
from app.plugins.assessment.theory_design_execution import check_lease, require_pending_design
from app.storage.transactions import transaction

_MIN_START_INTERVAL = 2.0
_RECHECK_SECONDS = 0.25
_CONNECT_RETRY_DELAYS = (1.0, 3.0)
_slots = BoundedSemaphore(2)
_start_lock = Lock()
_next_start = 0.0


def _wait_for_start(connection, context, provider, job_id, execution_id, paced):
    global _next_start
    while True:
        row = require_pending_design(connection, context)
        check_lease(connection, job_id, execution_id)
        saved = connection.execute('SELECT retry_at FROM provider_cooldown WHERE provider=?', (provider,)).fetchone()
        now = datetime.now(UTC)
        if saved and (retry_at := datetime.fromisoformat(saved[0])) > now:
            if retry_at >= design_deadline(row['updated_at']):
                raise ModelJobError('模型服务暂时限流', retry_at)
            sleep(min((retry_at - now).total_seconds(), _RECHECK_SECONDS))
            continue
        if not paced:
            return
        with _start_lock:
            now = monotonic()
            delay = _next_start - now
            if delay <= 0:
                _next_start = now + _MIN_START_INTERVAL
                return
        sleep(min(delay, _RECHECK_SECONDS))


def complete_design_call(connection, context, config, model, messages, job_id, execution_id):
    paced = isinstance(model, AgnesClient)
    provider = config['provider']
    retried_limit = False
    connection_delays = iter(_CONNECT_RETRY_DELAYS)
    while True:
        retry_delay = 0
        with _slots if paced else nullcontext():
            _wait_for_start(connection, context, provider, job_id, execution_id, paced)
            try:
                return complete_json(model, messages, config['max_tokens'])
            except AgnesRateLimitError as error:
                with transaction(connection):
                    remember_provider_cooldown(connection, provider, error.retry_at)
                if retried_limit:
                    raise
                retried_limit = True
            except AgnesConnectionError:
                retry_delay = next(connection_delays, None)
                if retry_delay is None:
                    raise
        if retry_delay:
            sleep(retry_delay)
