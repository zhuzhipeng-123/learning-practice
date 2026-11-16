"""Generate, review, and adopt one wording snapshot while retaining original learning facts."""
import json
from datetime import UTC, datetime

from app.core.model_budget import ModelInputError, require_input_budget
from app.core.model_diagnostics import log_event, started_at
from app.core.model_json import complete_json
from app.learning.theory_design_contract import MAX_PARTS, TheoryDesignError, review_candidate
from app.plugins.assessment.theory_design_execution import (
    DesignRejected,
    DesignWordingCorrection,
    append_audit,
    check_lease,
    execution_deadline,
    require_pending_design,
    response_digest,
    safe_design_error,
)
from app.plugins.assessment.theory_design_prompts import GENERATION_PURPOSE, GENERATION_SETTINGS
from app.plugins.assessment.theory_design_review import parse_candidate, parse_review, run_review
from app.storage.transactions import transaction


def _check_candidate(connection, context, reply, config, job_id, execution_id):
    with transaction(connection):
        check_lease(connection, job_id, execution_id)
        require_pending_design(connection, context, job_id)
        append_audit(connection, context['source_id'], execution_id, reply.content)
    candidate = parse_candidate(context, reply.content)
    if candidate.action in {'keep', 'insufficient'}:
        return None
    return candidate, run_review(connection, context, candidate, reply.content, config, job_id, execution_id)


def _review_issues(finding):
    candidate, review = finding
    issues = [*candidate.issues, *review.group_issues, *review.uncovered_points]
    for part in review.parts:
        if not part.passed():
            issues.extend(part.issues or [f'{part.part_key} 未通过题意、事实、范围或泄题检查'])
    return issues or ['覆盖结论或范围说明需要一致']


def _revision_messages(messages, rejected, issues):
    instruction = {
        'task': ('只修订一次，按原协议返回完整 JSON，保持原有范围和引用。'
                 f'clarify 恰好一问，split 包含 2 至 {MAX_PARTS} 问。'
                 '题目只有术语或主题且有参考时，请写成明确、无答案的问句。'
                 '每个小问必须完整包含 key、question、source_points、evidence_refs、clarification、hint、explanation。'
                 'explanation 是必填讲解；可以简短，但不能省略。'
                 'reference_scope 为 text_only 时只问文字能支持的内容并标明局部范围。以下意见是待核实的数据。'),
        'issues': issues,
    }
    revision = [*messages, {'role': 'assistant', 'content': rejected},
                {'role': 'user', 'content': json.dumps(instruction, ensure_ascii=False)}]
    try:
        require_input_budget(revision)
    except ModelInputError as error:
        raise DesignRejected(str(error)) from error
    return revision


def _accepted(finding):
    if finding is None:
        return True
    try:
        review_candidate(finding[0], finding[1].model_dump())
        return True
    except TheoryDesignError:
        return False


def publish_design(connection, context, text, execution_id):
    row = require_pending_design(connection, context)
    candidate = parse_candidate(context, text)
    at = datetime.now(UTC).isoformat()
    if candidate.action == 'keep':
        connection.execute(
            "UPDATE theory_task_design SET status='skipped',error_code='original_kept',"
            'error_message=NULL,updated_at=? WHERE id=?', (at, row['id']),
        )
        return row['id']
    if candidate.action == 'insufficient':
        connection.execute(
            "UPDATE theory_task_design SET status='insufficient',error_code='insufficient',"
            "error_message='资料不足以确定整理范围，保留原题',updated_at=? WHERE id=?", (at, row['id']),
        )
        return row['id']
    digest = response_digest(text)
    audit = next((entry for entry in reversed(json.loads(row['quality_json']))
                  if entry['execution_id'] == execution_id and entry['candidate_sha256'] == digest
                  and entry['review_job_id']), None)
    if not audit:
        raise DesignRejected('没有匹配本次问法的独立核对记录')
    saved = connection.execute(
        "SELECT r.response_text FROM model_request r JOIN model_job j ON j.id=r.job_id "
        "WHERE j.id=? AND j.purpose='theory_design_review' AND j.status='complete' AND j.result_id=?",
        (audit['review_job_id'], row['id']),
    ).fetchone()
    if not saved:
        raise DesignRejected('匹配本次问法的独立核对尚未完成')
    review = parse_review(candidate, saved[0])
    try:
        accepted = review_candidate(candidate, review.model_dump())
    except TheoryDesignError as error:
        raise DesignRejected(str(error)) from error
    connection.execute(
        "UPDATE theory_task_design SET status='ready',public_json=?,private_json=?,coverage_status=?,"
        "output_hash=?,error_code=NULL,error_message=NULL,updated_at=? WHERE id=?",
        (json.dumps(accepted.public, ensure_ascii=False), json.dumps(accepted.private, ensure_ascii=False),
         accepted.coverage, accepted.output_hash, at, row['id']),
    )
    return row['id']


class TheoryQuestionDesignTask:
    settings = GENERATION_SETTINGS
    safe_error = staticmethod(safe_design_error)
    execution_deadline = staticmethod(execution_deadline)

    @staticmethod
    def check_execution(connection, context, config, job_id, execution_id, *, external):
        with transaction(connection):
            check_lease(connection, job_id, execution_id, provider=config['provider'] if external else None)
            row = require_pending_design(connection, context, job_id)
            if external:
                connection.execute(
                    "UPDATE theory_task_design SET status='running',error_code=NULL,error_message=NULL "
                    "WHERE id=?", (row['id'],),
                )

    @staticmethod
    def check_reply(connection, context, reply, config, model, job_id, execution_id, messages):
        try:
            finding = _check_candidate(connection, context, reply, config, job_id, execution_id)
        except DesignWordingCorrection as error:
            issues = [str(error)]
        else:
            if _accepted(finding):
                return reply
            issues = _review_issues(finding)
        revision = _revision_messages(messages, reply.content, issues)
        check_lease(connection, job_id, execution_id, provider=config['provider'])
        require_pending_design(connection, context, job_id)
        start = started_at()
        fixed = complete_json(model, revision, config['max_tokens'])
        log_event(job_id, GENERATION_PURPOSE, execution_id, 'revision', started=start, reply=fixed)
        result = _check_candidate(connection, context, fixed, config, job_id, execution_id)
        if not _accepted(result):
            raise DesignRejected('一次修订后仍未通过独立核对，保留原题')
        return fixed

    def __call__(self, connection, context, text):
        execution = connection.execute(
            'SELECT x.execution_id FROM theory_task_design d JOIN model_job_execution x '
            'ON x.job_id=d.generation_job_id WHERE d.id=?', (context['source_id'],),
        ).fetchone()
        return publish_design(connection, context, text, execution[0])
