"""Join an optional question design worker to confirmed practice allocations."""
import json
import logging

from app.config import theory_design_enabled
from app.core.plugin_runtime import PluginUnavailable, runtime_for
from app.storage.transactions import transaction

LOGGER = logging.getLogger(__name__)


def design_worker(connection):
    registry = runtime_for(connection)
    capability = registry.capabilities.get('assessment.public') if registry and theory_design_enabled() else None
    if capability and hasattr(capability, 'prepare_design') and hasattr(capability, 'schedule_design'):
        return capability
    return None


def prepare_allocated_designs(connection, task_ids):
    worker = design_worker(connection)
    if worker is not None:
        for task_id in task_ids:
            try:
                worker.prepare_design(connection, task_id)
            except PluginUnavailable:
                # The owning runtime ended while the original allocation was saving.
                break


def collect_daily_designs(connection, task_ids, pending):
    if pending is not None and task_ids:
        prepare_allocated_designs(connection, task_ids)
        pending.extend(task_ids)


def dispatch_allocated_designs(connection, task_ids):
    if not task_ids:
        return
    worker = design_worker(connection)
    if worker is None:
        return
    try:
        ids = connection.execute(
            "SELECT id FROM theory_task_design WHERE status='queued' "
            'AND task_id IN (SELECT value FROM json_each(?)) ORDER BY rowid', (json.dumps(task_ids),),
        ).fetchall()
        for row in ids:
            dispatch_design(connection, worker, row['id'])
    except Exception:
        LOGGER.exception('Could not dispatch designs after a confirmed allocation')


def dispatch_design(connection, worker, design_id):
    try:
        return worker.schedule_design(connection, design_id)
    except PluginUnavailable:
        return None
    except Exception:
        LOGGER.exception('Theory design dispatch failed for %s', design_id)
        with transaction(connection):
            connection.execute(
                "UPDATE theory_task_design SET error_code='dispatch_failed',"
                "error_message='后台整理未派发，可按原请求继续' WHERE id=? AND status='queued'",
                (design_id,),
            )
        return None
