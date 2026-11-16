"""Run a separate, frozen review request for each candidate and revision."""
import json
from datetime import UTC, datetime

from pydantic import ValidationError

from app.core.llm_config import freeze_request
from app.core.model_budget import ModelInputError
from app.core.model_jobs import create_job
from app.core.model_json import parse_model_json
from app.core.plugin_runtime import execute_model
from app.learning.theory_design_contract import (
    TheoryDesignError,
    TheoryWordingCorrection,
    validate_candidate,
    validate_review,
)
from app.learning.theory_design_guide import DesignGuide
from app.plugins.assessment.theory_design_execution import (
    DesignRejected,
    DesignWordingCorrection,
    append_audit,
    check_lease,
    execution_deadline,
    require_pending_design,
    safe_design_error,
)
from app.plugins.assessment.theory_design_prompts import (
    REVIEW_FINDINGS_RULE,
    REVIEW_PURPOSE,
    REVIEW_SETTINGS,
)
from app.storage.ids import new_id
from app.storage.transactions import transaction


def parse_candidate(context, text):
    try:
        return validate_candidate(parse_model_json(text), original_question=context['question'],
                                  reference_ids=set(context['reference_ids']),
                                  text_only=context.get('reference_scope') == 'text_only')
    except ValidationError as error:
        raise DesignRejected('模型整理未返回完整合法的小问和讲解') from error
    except TheoryWordingCorrection as error:
        raise DesignWordingCorrection(str(error)) from error
    except TheoryDesignError as error:
        raise DesignRejected(str(error)) from error


def parse_review(candidate, text):
    try:
        return validate_review(candidate, parse_model_json(text))
    except ValidationError as error:
        raise DesignRejected('独立核对结果不符合逐项核对格式') from error
    except TheoryDesignError as error:
        raise DesignRejected(str(error)) from error


def _first_review_config(connection, prefix):
    row = connection.execute(
        'SELECT r.config_json FROM model_job j JOIN model_request r ON r.job_id=j.id '
        'WHERE j.purpose=? AND substr(j.business_key,1,?)=? ORDER BY j.rowid LIMIT 1',
        (REVIEW_PURPOSE, len(prefix), prefix),
    ).fetchone()
    return json.loads(row[0]) if row else None


def run_review(connection, context, candidate, text, config, generation_job, execution_id):
    design_id = context['source_id']
    key = f'{design_id}:{execution_id}:{new_id("check")}'
    prefix = f'{REVIEW_PURPOSE}:{design_id}:'
    review_context = {
        **context, 'candidate': candidate.model_dump(), 'review_findings_rule': REVIEW_FINDINGS_RULE,
    }
    try:
        with transaction(connection):
            check_lease(connection, generation_job, execution_id, provider=config['provider'])
            require_pending_design(connection, context, generation_job)
            review_config = _first_review_config(connection, prefix)
            job = new_id('job')
            create_job(connection, job, f'{REVIEW_PURPOSE}:{key}', REVIEW_PURPOSE, datetime.now(UTC).isoformat())
            freeze_request(connection, job, REVIEW_PURPOSE, review_context, config_override=review_config,
                           design_guide=DesignGuide.from_config(config))
            append_audit(connection, design_id, execution_id, text, job)
    except ModelInputError as error:
        raise DesignRejected(str(error)) from error
    result = execute_model(connection, REVIEW_PURPOSE, design_id, key)
    return parse_review(candidate, result['response_text'])


class TheoryDesignReviewTask:
    settings = REVIEW_SETTINGS
    safe_error = staticmethod(safe_design_error)
    execution_deadline = staticmethod(execution_deadline)

    @staticmethod
    def check_execution(connection, context, config, job_id, execution_id, *, external):
        provider = config['provider'] if external else None
        check_lease(connection, job_id, execution_id, provider=provider)
        design = require_pending_design(connection, context)
        audit = next((item for item in json.loads(design['quality_json'])
                      if item['review_job_id'] == job_id), None)
        if not audit:
            raise DesignRejected('核对请求未绑定原整理任务')
        check_lease(connection, design['generation_job_id'], audit['execution_id'], provider=provider)

    def __call__(self, connection, context, text):
        candidate = validate_candidate(context['candidate'], original_question=context['question'],
                                       reference_ids=set(context['reference_ids']),
                                       text_only=context.get('reference_scope') == 'text_only')
        parse_review(candidate, text)
        # Negative reviews are valid observations. Only generation can publish.
        return context['source_id']
