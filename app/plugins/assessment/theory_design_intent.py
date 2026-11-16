"""Persist a recoverable model intent without performing any network work."""
import logging
from datetime import UTC, datetime

from app.core.llm_config import agnes_configured, freeze_request
from app.core.model_budget import ModelInputError
from app.core.model_jobs import create_job
from app.core.plugin_runtime import PluginUnavailable, assert_purpose_available
from app.plugins.assessment.theory_design_context import (
    DesignSourceUnavailable,
    frozen_design_context,
)
from app.plugins.assessment.theory_design_prompts import GENERATION_PURPOSE
from app.storage.ids import new_id
from app.storage.transactions import atomic, transaction


def _insert_intent(connection, task_id, version_id, design_id, status, at, *, job=None, error=None):
    code, message = error or (None, None)
    connection.execute(
        """INSERT INTO theory_task_design
           (id,task_id,question_version_id,status,generation_job_id,error_code,error_message,created_at,updated_at)
           VALUES (?,?,?,?,?,?,?,?,?)""",
        (design_id, task_id, version_id, status, job, code, message, at, at),
    )


@atomic
def prepare_design(connection, task_id):
    task = connection.execute(
        'SELECT t.question_version_id,t.origin,t.status,q.question_type,q.source_kind '
        'FROM task t JOIN question q ON q.id=t.question_id WHERE t.id=?', (task_id,),
    ).fetchone()
    if not task or task['question_type'] != 'theory' or task['source_kind'] != 'feishu':
        return None
    existing = connection.execute('SELECT id FROM theory_task_design WHERE task_id=?', (task_id,)).fetchone()
    if existing:
        return existing['id']
    if task['origin'] not in {'daily', 'free_practice'} or task['status'] != 'pending':
        return None
    assert_purpose_available(connection, GENERATION_PURPOSE)
    design_id = new_id('design')
    version, at = task['question_version_id'], datetime.now(UTC).isoformat()
    if not agnes_configured():
        _insert_intent(connection, task_id, version, design_id, 'skipped', at,
                       error=('no_model', '尚未配置模型，保留原题'))
        return design_id
    try:
        with transaction(connection):
            context = frozen_design_context(connection, task_id, design_id)
            job = new_id('job')
            create_job(connection, job, f'{GENERATION_PURPOSE}:{design_id}', GENERATION_PURPOSE, at)
            freeze_request(connection, job, GENERATION_PURPOSE, context)
            _insert_intent(connection, task_id, version, design_id, 'queued', at, job=job)
    except (DesignSourceUnavailable, ModelInputError) as error:
        _insert_intent(connection, task_id, version, design_id, 'skipped', at,
                       error=('source_unavailable', str(error)))
    except PluginUnavailable:
        raise
    except Exception:
        logging.getLogger(__name__).exception('Failed to prepare theory design for %s', task_id)
        _insert_intent(connection, task_id, version, design_id, 'skipped', at,
                       error=('prepare_failed', '题意整理准备未完成，保留原题'))
    return design_id
