"""Run a separate, frozen review request for each candidate and revision."""
import json
from datetime import UTC, datetime

from pydantic import ValidationError

from app.core.llm_config import freeze_request
from app.core.model_budget import ModelInputError, require_input_budget
from app.core.model_jobs import create_job
from app.core.model_json import ModelJSONError, parse_model_json
from app.core.plugin_runtime import execute_model
from app.learning.theory_design_contract import (
    DesignCandidate,
    TheoryDesignError,
    TheoryQuestionFitError,
    TheoryWordingCorrection,
    assemble_wording,
    question_before_answer,
    straightforward_question,
    validate_candidate,
    validate_review,
    visual_reading_gap,
)
from app.learning.theory_design_guide import DesignGuide
from app.plugins.assessment.theory_design_execution import (
    DesignQuestionFitCorrection,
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
from app.plugins.assessment.theory_design_transport import complete_design_call
from app.storage.ids import new_id
from app.storage.transactions import transaction


def _normalize_structured_candidate(payload, context):
    action = payload.get('action')
    decision = {'format_version': payload.get('format_version'), 'action': action}
    if action == 'keep':
        stem = question_before_answer(context['question'])
        quote = context['reference'].strip()
        if not stem or not 0 < len(quote) <= 1500:
            return decision
        action = 'clarify'
        payload = {
            **decision, 'action': action, 'claimed_coverage': 'full',
            'parts': [{'key': 'p1', 'question': stem + '？', 'answer_quotes': [quote]}],
        }
    if action == 'insufficient':
        return {
            **decision, 'shared_context': '', 'scope_note': '', 'parts': [], 'claimed_coverage': 'unknown',
            'issues': payload.get('issues') or ['本次没有得到可核对的问法，需要重查冻结参考'],
        }
    if action not in {'clarify', 'split'} or not isinstance(payload.get('parts'), list):
        return payload
    coverage = payload.get('claimed_coverage', 'partial')
    scope_note = payload.get('scope_note', '')
    if coverage == 'partial' and isinstance(scope_note, str) and not scope_note.strip():
        scope_note = '练习限于冻结参考支持的考点。'
    result = {
        'format_version': payload.get('format_version'), 'action': action, 'shared_context': '',
        'issues': payload.get('issues', []), 'claimed_coverage': coverage, 'scope_note': scope_note,
    }
    excerpt_options = context.get('reference_excerpt_options', {})
    parts = []
    for part in payload['parts']:
        if not isinstance(part, dict):
            parts.append(part)
            continue
        evidence_refs = part.get('evidence_refs', [])
        answer_ids = part.get('answer_ids')
        quotes = part.get('answer_quotes')
        if (isinstance(evidence_refs, list) and evidence_refs
                and all(isinstance(key, str) and key in excerpt_options for key in evidence_refs)):
            if answer_ids is None and not quotes:
                answer_ids = evidence_refs
            evidence_refs = []
        if answer_ids is not None:
            if (not isinstance(answer_ids, list) or not 1 <= len(answer_ids) <= 8
                    or any(type(number) not in (int, str) or str(number) not in excerpt_options
                           for number in answer_ids)):
                raise DesignWordingCorrection('讲解引用的编号不在冻结摘录列表中，请选用有效编号或改用原文')
            quotes = [excerpt_options[str(number)] for number in answer_ids]
        if isinstance(quotes, str):
            quotes = [quotes]
        conditions = part.get('conditions', [])
        if isinstance(conditions, list):
            conditions = [{'text': item, 'source_quote': item} if isinstance(item, str) else item for item in conditions]
        parts.append({
            'key': part.get('key'), 'question': part.get('question'),
            'evidence_refs': evidence_refs, 'clarification': part.get('clarification', ''),
            'hint': part.get('hint', ''), 'source_points': ['见本题已编号的原文摘录'], 'answer_quotes': quotes,
            'conditions': conditions, 'explanation': '见参考摘录',
        })
    return {**result, 'parts': parts}


def parse_candidate(context, text):
    try:
        payload = parse_model_json(text)
        if context.get('structured_wording') and isinstance(payload, dict):
            payload = _normalize_structured_candidate(payload, context)
        if (context.get('structured_wording') and isinstance(payload, dict)
                and payload.get('action') in {'clarify', 'split'}):
            original = context['question']
            if context.get('reference_scope') != 'text_only' and straightforward_question(original):
                payload = {'format_version': payload.get('format_version'), 'action': 'keep'}
            elif (stem := question_before_answer(original)) and isinstance(payload.get('parts'), list):
                first = next((part for part in payload['parts'] if isinstance(part, dict) and part.get('answer_quotes')), None)
                if first is not None:
                    reference = context['reference'].strip()
                    payload.update(action='clarify', claimed_coverage='full',
                                   scope_note='作答任务沿用原题，题干隐去已经提供的答案。', shared_context='',
                                   parts=[{**first, 'question': stem + '？', 'key': 'p1', 'conditions': [],
                                           'answer_quotes': [reference] if 0 < len(reference) <= 1500
                                           else first['answer_quotes']}])
        if (context.get('structured_wording') and context.get('reference_scope') == 'text_only'
                and isinstance(payload, dict) and payload.get('action') in {'clarify', 'split'}):
            payload.update(claimed_coverage='partial', scope_note='仅覆盖冻结参考中的文字，不使用图示细节。')
        if isinstance(payload, dict) and payload.get('action') == 'keep':
            if context.get('structured_wording') and visual_reading_gap(context):
                payload = {'format_version': payload.get('format_version'), 'action': 'insufficient',
                           'issues': ['冻结文字明确缺少题目要求的图示读数']}
            # A keep decision can omit fields used only for a rewritten question.
            payload = {
                'shared_context': '', 'scope_note': '', 'claimed_coverage': 'unknown',
                'parts': [], 'issues': [], **payload,
            }
        candidate = validate_candidate(payload, original_question=context['question'],
                                       reference_ids=set(context['reference_ids']),
                                       text_only=context.get('reference_scope') == 'text_only')
        return assemble_wording(candidate, context)
    except ModelJSONError as error:
        if not context.get('structured_wording'):
            raise
        raise DesignWordingCorrection('模型整理返回的 JSON 不完整，请只输出符合协议的 JSON 对象') from error
    except ValidationError as error:
        raise DesignWordingCorrection('模型整理的字段格式、小问或必填讲解不完整；按协议补齐后重新输出') from error
    except TheoryQuestionFitError as error:
        raise DesignQuestionFitCorrection(str(error)) from error
    except TheoryWordingCorrection as error:
        raise DesignWordingCorrection(str(error)) from error
    except TheoryDesignError as error:
        raise DesignRejected(str(error)) from error


def parse_review(candidate, text):
    try:
        payload = parse_model_json(text)
        if isinstance(payload, dict) and isinstance(payload.get('parts'), list):
            for part in payload['parts']:
                if not isinstance(part, dict):
                    continue
                if 'key' in part and 'part_key' not in part:
                    part['part_key'] = part.pop('key')
                if isinstance(indices := part.get('answer_refs'), list):
                    part['answer_refs'] = [int(index) if isinstance(index, str) and index in '12345678'
                                           and len(index) == 1 else index for index in indices]
                if isinstance(safe := part.get('clarification_safe'), bool):
                    part['clarification_safe'] = 'pass' if safe else 'fail'
        return validate_review(candidate, payload)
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
        **{key: value for key, value in context.items() if key != 'reference_excerpt_options'},
        'candidate': candidate.model_dump(), 'review_findings_rule': REVIEW_FINDINGS_RULE,
    }
    if context.get('evidence_review'):
        review_context['learner_view'] = {
            'shared_context': candidate.shared_context,
            'questions': [part.question for part in candidate.parts],
        }
    if context.get('structured_wording'):
        review_context['answer_view'] = {
            part.key: {str(index): quote for index, quote in enumerate(part.answer_quotes, 1)}
            for part in candidate.parts
        }
    try:
        with transaction(connection):
            check_lease(connection, generation_job, execution_id)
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
    complete_with_cooldown = staticmethod(complete_design_call)

    @staticmethod
    def check_execution(connection, context, config, job_id, execution_id, *, external):
        check_lease(connection, job_id, execution_id)
        design = require_pending_design(connection, context)
        audit = next((item for item in json.loads(design['quality_json'])
                      if item['review_job_id'] == job_id), None)
        if not audit:
            raise DesignRejected('核对请求未绑定原整理任务')
        check_lease(connection, design['generation_job_id'], audit['execution_id'])

    @staticmethod
    def check_reply(connection, context, reply, config, model, job_id, execution_id, messages):
        if not context.get('structured_wording'):
            return reply
        candidate = DesignCandidate.model_validate(context['candidate'])
        expected = {part.key: list(range(1, len(part.answer_quotes) + 1)) for part in candidate.parts}
        try:
            review = parse_review(candidate, reply.content)
        except (DesignRejected, ModelJSONError):
            reason = '上一次结果不符合核对格式。'
        else:
            if any(not part.checks_passed() or part.conditions_preserved != 'pass' for part in review.parts):
                return reply
            issues = [*review.group_issues, *(issue for part in review.parts for issue in part.issues)]
            private_answer_claim = any(
                ('讲解' in issue or 'explanation' in issue) and
                any(word in issue for word in ('包含', '给出', '泄露', '直接', '学习者无需'))
                for issue in issues
            )
            if private_answer_claim:
                reason = '上一次各项检查均通过，但意见把主动展开后可见的答案当成了题面。请按学习者默认视图重查。'
            elif any(sorted(part.answer_refs) != expected[part.part_key] for part in review.parts):
                reason = '上一次各项检查均通过，但没有准确核对各小问自己展示的摘录。'
            elif review.coverage == 'partial' and review.group_issues and review.uncovered_points:
                reason = '各小问已通过，请区分未覆盖的考点与阻止采用的实质缺陷。'
            else:
                return reply
        keys = '、'.join(expected)
        indices = json.dumps(expected, ensure_ascii=False)
        corrected = [*messages, {'role': 'assistant', 'content': reason},
                     {'role': 'user', 'content': f'重新核对同一候选，只输出完整 JSON。'
                      f'parts 只能包含 {keys}，每个题号一条。不得新增题号。'
                      '只在 learner_view 找默认可见的泄题，不能把 answer_view 当题干。'
                      '局部练习没有涵盖的额外考点填 uncovered_points。实际问法能回答时，不能因此填 group_issues。'
                      f'各题只审核 answer_view 内本题的摘录，全部支持整问时 answer_refs 为 {indices} 的对应列表。'
                      '摘录有真实缺口时标出不通过并说明。'}]
        require_input_budget(corrected)
        return complete_design_call(connection, context, config, model, corrected, job_id, execution_id)

    def __call__(self, connection, context, text):
        candidate = validate_candidate(context['candidate'], original_question=context['question'],
                                       reference_ids=set(context['reference_ids']),
                                       text_only=context.get('reference_scope') == 'text_only')
        parse_review(candidate, text)
        # Negative reviews are valid observations. Only generation can publish.
        return context['source_id']
