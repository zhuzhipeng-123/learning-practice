"""Scope and lease checks shared by generation and its independent review."""
import hashlib
import json
from datetime import UTC, datetime

from app.core.model_jobs import ModelJobError, assert_job_owner
from app.core.model_json import ModelJSONError
from app.learning.theory_design_timing import (
    TIMEOUT_CODE,
    TIMEOUT_MESSAGE,
    design_deadline,
    design_wait_ms,
)


class DesignStopped(ModelJobError):
    """The original task can no longer accept an alternate question."""


class DesignRejected(ModelJobError):
    """A fixed validation error suitable for a recovery message."""


class DesignWordingCorrection(DesignRejected):
    """An invalid wording decision that can use the one permitted revision."""


def design_row(connection, design_id):
    return connection.execute(
        'SELECT d.*,t.status AS task_status,j.status AS job_status,j.result_id,'
        '(EXISTS(SELECT 1 FROM attempt WHERE task_id=t.id) OR '
        "EXISTS(SELECT 1 FROM interview_session WHERE task_id=t.id AND status='active')) AS started "
        'FROM theory_task_design d JOIN task t ON t.id=d.task_id '
        'LEFT JOIN model_job j ON j.id=d.generation_job_id WHERE d.id=?', (design_id,),
    ).fetchone()


def require_pending_design(connection, context, job_id=None):
    row = design_row(connection, context['source_id'])
    if (row is None or row['question_version_id'] != context['question_version_id']
            or (job_id is not None and row['generation_job_id'] != job_id)):
        raise DesignRejected('原题版本或整理请求不一致，未采用模型结果')
    if row['task_status'] != 'pending' or row['started']:
        raise DesignStopped('原任务已开始、完成或移出，保留当时的问法')
    if row['error_code'] == TIMEOUT_CODE or design_wait_ms(row) == 0:
        raise DesignRejected(TIMEOUT_MESSAGE)
    return row


def execution_deadline(connection, request):
    row = require_pending_design(connection, json.loads(request['input_json']))
    return design_deadline(row['updated_at'])


def check_lease(connection, job_id, execution_id, *, provider=None):
    assert_job_owner(connection, job_id, execution_id)
    now = datetime.now(UTC)
    lease = connection.execute(
        'SELECT lease_expires_at FROM model_job_execution WHERE job_id=? AND execution_id=?',
        (job_id, execution_id),
    ).fetchone()
    if not lease or datetime.fromisoformat(lease[0]) <= now:
        raise DesignRejected('本次执行权已过期，迟到结果未采用')
    if provider:
        row = connection.execute('SELECT retry_at FROM provider_cooldown WHERE provider=?',
                                 (provider,)).fetchone()
        if row and datetime.fromisoformat(row[0]) > now:
            raise ModelJobError('模型服务暂时限流', datetime.fromisoformat(row[0]))


def response_digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def safe_design_error(error):
    if isinstance(error, (DesignStopped, DesignRejected, ModelJSONError)):
        return error
    retry = getattr(error, 'retry_at', None)
    message = '模型服务暂时限流' if retry else '模型整理暂未完成，请按原请求重试'
    return ModelJobError(message, retry, in_progress=getattr(error, 'in_progress', False))


def append_audit(connection, design_id, execution_id, text, review_job_id=None):
    record = {'execution_id': execution_id, 'candidate_sha256': response_digest(text),
              'review_job_id': review_job_id}
    if review_job_id is None:
        record['response_text'] = text
    connection.execute(
        "UPDATE theory_task_design SET quality_json=json_insert(quality_json,'$[#]',json(?)) WHERE id=?",
        (json.dumps(record), design_id),
    )
