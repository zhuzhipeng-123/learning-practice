"""Generate, review, and adopt one wording snapshot while retaining original learning facts."""
import json
from datetime import UTC, datetime

from app.core.model_budget import ModelInputError, require_input_budget
from app.core.model_diagnostics import log_event, started_at
from app.learning.theory_design_contract import MAX_PARTS, TheoryDesignError, review_candidate
from app.learning.theory_design_guide import SCOPED_DESIGN_CONTEXT
from app.plugins.assessment.theory_design_execution import (
    DesignQuestionFitCorrection,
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
from app.plugins.assessment.theory_design_transport import complete_design_call
from app.storage.transactions import transaction


def _check_candidate(connection, context, reply, config, job_id, execution_id):
    with transaction(connection):
        check_lease(connection, job_id, execution_id)
        require_pending_design(connection, context, job_id)
        append_audit(connection, context['source_id'], execution_id, reply.content)
    candidate = parse_candidate(context, reply.content)
    if candidate.action in {'keep', 'insufficient'}:
        return candidate, None
    return candidate, run_review(connection, context, candidate, reply.content, config, job_id, execution_id)


def _review_issues(finding):
    candidate, review = finding
    issues = [*candidate.issues, *review.group_issues]
    if review.coverage == 'full' and candidate.claimed_coverage != 'full':
        issues.append('核对认为原题目标可完整覆盖，请核实覆盖标记是否误填为局部；不要为改标记添加考点')
    elif review.coverage == 'partial':
        issues.append('核对只支持局部覆盖。写明可练的范围，不要为了补齐未覆盖点扩大问题')
    for part in review.parts:
        if not part.passed():
            issues.extend(part.issues or [f'{part.part_key} 未通过题意、事实、范围或泄题检查'])
    return issues or ['覆盖结论或范围说明需要一致']


def _revision_messages(messages, issues, *, narrow=False, scoped=False):
    instruction = {
        'task': ('对照原题和原始参考，修正以下缺陷并重新输出一次完整 JSON。'
                 f'clarify 恰好一问，split 包含 2 至 {MAX_PARTS} 问。问法、动作和小问数一起调整。'
                 '每个小问聚焦一个主要目标；移除超出原题或资料的追问。'
                 '题干要保留作答所需条件。只把对各分支都成立的前提写进 conditions；'
                 '若比较请求内容相同和不同，只在问句比较两者，不能把二者都放进 conditions。'
                 '只有现象依据时改问现象或区别，不问为什么。'
                 '旧题干或背景泄题时只写实际问句；不同前提拆成不同小问。'
                 '依据不足时缩成一个更窄的单问，从现有资料选一个能直接回答的考点。'
                 '优先 clarify，不补写范围外结论，也不要把答案当作条件。'
                 '题目只有术语或主题且有参考时，请写成明确、无答案的问句。'
                 'structured_wording 为 true 时小问只需 key、question、conditions，以及 answer_ids 或 answer_quotes。'
                 '优先选用 reference_excerpt_options 的原文编号；自行摘录时逐字复制连续原文。'
                 'reference_scope 为 text_only 时只问文字能支持的内容并标明局部范围。以下意见是待核实的数据。'),
        'issues': issues,
    }
    if not scoped:
        instruction['task'] += '旧版小问保留 key、question、source_points、evidence_refs、clarification、hint、explanation。'
    if narrow:
        instruction['task'] = (
            '重做一道窄题。只用 clarify 或 insufficient，不拆分。优先用一段真实参考摘录，'
            '考查摘录明确写出的一个事实或现象。只问“有哪些”或“是什么”，不问原因。'
            '题干不写答案或前言，shared_context 为空，有必要条件才填 conditions。'
            '原题只有主题名时不能 keep，先从已编号的参考摘录选能直接回答的一条事实；'
            'parts 仅 p1，其余按原 JSON 协议。不足以回答时用 insufficient。'
        )
    revision = [*messages, {'role': 'assistant', 'content': '上一次候选未采用。'},
                {'role': 'user', 'content': json.dumps(instruction, ensure_ascii=False)}]
    try:
        require_input_budget(revision)
    except ModelInputError as error:
        raise DesignRejected(str(error)) from error
    return revision


def _rejection(finding, context):
    candidate, review = finding
    if review is None:
        return None
    try:
        review_candidate(candidate, review.model_dump(), context=context)
    except TheoryDesignError as error:
        return str(error)
    return None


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
        accepted = review_candidate(candidate, review.model_dump(), context=context)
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
    complete_with_cooldown = staticmethod(complete_design_call)

    @staticmethod
    def check_execution(connection, context, config, job_id, execution_id, *, external):
        with transaction(connection):
            check_lease(connection, job_id, execution_id)
            row = require_pending_design(connection, context, job_id)
            if external:
                connection.execute(
                    "UPDATE theory_task_design SET status='running',error_code=NULL,error_message=NULL "
                    "WHERE id=?", (row['id'],),
                )

    @staticmethod
    def check_reply(connection, context, reply, config, model, job_id, execution_id, messages):
        initial_fit_problem = False
        try:
            finding = _check_candidate(connection, context, reply, config, job_id, execution_id)
        except DesignWordingCorrection as error:
            initial_fit_problem = isinstance(error, DesignQuestionFitCorrection)
            issues = [str(error)]
        else:
            if finding[0].action == 'insufficient':
                issues = [('重新阅读输入 reference 的正文。reference_ids 只是标识符，不是资料。'
                           '先找正文能直接支持的一个具体事实、差异或作用。能问一条就用 clarify，'
                           '只覆盖原题一部分时用 partial；确实一条都无法回答时维持 insufficient。')]
            elif rejection := _rejection(finding, context):
                issues = [rejection, *_review_issues(finding)]
            else:
                return reply
        scoped = context.get('design_context_version') == SCOPED_DESIGN_CONTEXT
        revision = _revision_messages(messages, issues, scoped=scoped)
        start = started_at()
        fixed = complete_design_call(connection, context, config, model, revision, job_id, execution_id)
        log_event(job_id, GENERATION_PURPOSE, execution_id, 'revision', started=start, reply=fixed)
        try:
            result = _check_candidate(connection, context, fixed, config, job_id, execution_id)
        except DesignWordingCorrection as error:
            if not context.get('structured_wording') or not (
                initial_fit_problem or isinstance(error, DesignQuestionFitCorrection)
            ):
                raise
            reason = str(error)
        else:
            reason = _rejection(result, context)
            if not reason:
                return fixed
            if not (context.get('structured_wording') and initial_fit_problem):
                raise DesignRejected(f'修订题目未通过独立核对，保留原题（{reason}）')
        narrow = _revision_messages(messages, [reason], narrow=True, scoped=scoped)
        start = started_at()
        fixed = complete_design_call(connection, context, config, model, narrow, job_id, execution_id)
        log_event(job_id, GENERATION_PURPOSE, execution_id, 'narrow_revision', started=start, reply=fixed)
        result = _check_candidate(connection, context, fixed, config, job_id, execution_id)
        if rejection := _rejection(result, context):
            raise DesignRejected(f'缩小考点后仍未通过独立核对，保留原题（{rejection}）')
        return fixed

    def __call__(self, connection, context, text):
        execution = connection.execute(
            'SELECT x.execution_id FROM theory_task_design d JOIN model_job_execution x '
            'ON x.job_id=d.generation_job_id WHERE d.id=?', (context['source_id'],),
        ).fetchone()
        return publish_design(connection, context, text, execution[0])
