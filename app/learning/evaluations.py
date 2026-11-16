import json
import sqlite3
from datetime import UTC, datetime
from typing import Any

from app.learning.practice import adopt_theory_evaluation
from app.learning.theory_design_evidence import GUIDED_RUBRIC

ALLOWED_VERDICTS = {"aligned", "needs_review", "unable_to_assess"}


class EvaluationValidationError(RuntimeError):
    """Model output cannot be safely adopted."""


def validate_evaluation(payload: dict[str, Any], allowed_reference_ids: set[str]) -> None:
    if not isinstance(payload, dict):
        raise EvaluationValidationError("evaluation must be a JSON object")
    verdict = payload.get("verdict")
    if not isinstance(verdict, str) or verdict not in ALLOWED_VERDICTS:
        raise EvaluationValidationError("invalid verdict")
    reference_status = payload.get('reference_status')
    if reference_status is not None:
        if not isinstance(reference_status, str) or reference_status not in {'sufficient', 'insufficient', 'contradictory'}:
            raise EvaluationValidationError('参考充分性状态无效')
        if reference_status != 'sufficient' and verdict != 'unable_to_assess':
            raise EvaluationValidationError('模型声明参考依据不足或矛盾，却给出评分；本次结果未采用，请核对或重试')
    evidence_refs = payload.get("evidence_refs")
    if not isinstance(evidence_refs, list):
        raise EvaluationValidationError("evidence_refs must be a list")
    if any(not isinstance(reference_id, str) or reference_id not in allowed_reference_ids
           for reference_id in evidence_refs):
        raise EvaluationValidationError("evaluation referenced unknown source material")
    for field in ("covered_points", "missing_points", "errors"):
        if not isinstance(payload.get(field), list) or any(not isinstance(item, str) for item in payload[field]):
            raise EvaluationValidationError(f"{field} must be a list of strings")
    if not isinstance(payload.get("brief_feedback"), str):
        raise EvaluationValidationError("brief_feedback must be text")
    if verdict == 'aligned' and (payload['errors'] or payload['missing_points']):
        raise EvaluationValidationError('模型结论说通过，但同时列出了错误或核心遗漏，本次未采用；请重试或手动评价')


def validate_guided_evaluation(payload, allowed_reference_ids, frozen_input, reference_available):
    if set(payload) != {'reference_status', 'verdict', 'covered_points', 'missing_points', 'errors',
                        'brief_feedback', 'evidence_refs', 'parts'}:
        raise EvaluationValidationError('分题评价的整题字段无效')
    expected = {part['part_key']: part['state'] for part in frozen_input['user_answer']}
    parts = payload.get('parts')
    if not isinstance(parts, list) or len(parts) != len(expected):
        raise EvaluationValidationError('分题评价必须覆盖当前所有小问')
    status = payload.get('reference_status')
    if status is None or (status == 'sufficient' and not reference_available):
        raise EvaluationValidationError('分题评价的参考充分性与可用资料不一致')
    seen, verdicts = set(), set()
    for part in parts:
        if not isinstance(part, dict) or set(part) != {'part_key', 'answer_state', 'verdict', 'feedback', 'evidence_refs'}:
            raise EvaluationValidationError('分题评价字段无效')
        key, state, verdict = part['part_key'], part['answer_state'], part['verdict']
        if not isinstance(key, str) or key in seen or key not in expected or expected[key] != state:
            raise EvaluationValidationError('分题评价的题号或作答状态与原作答不匹配')
        if not isinstance(verdict, str) or verdict not in ALLOWED_VERDICTS or not isinstance(part['feedback'], str):
            raise EvaluationValidationError('分题判定或反馈无效')
        refs = part['evidence_refs']
        if not isinstance(refs, list) or any(not isinstance(ref, str) or ref not in allowed_reference_ids for ref in refs):
            raise EvaluationValidationError('分题评价引用了未提供的依据')
        if (state != 'answered' or status != 'sufficient') and verdict != 'unable_to_assess':
            raise EvaluationValidationError('没有实际回答或参考不足的小问不能给出知识判断')
        seen.add(key)
        verdicts.add(verdict)
    design = frozen_input['theory_design']
    if payload['verdict'] == 'aligned' and (
        verdicts != {'aligned'} or design['coverage_status'] != 'full' or design['submission_coverage'] != 'full'
    ):
        raise EvaluationValidationError('分项或覆盖不足以支持整题通过')
    if payload['verdict'] == 'needs_review' and 'needs_review' not in verdicts:
        raise EvaluationValidationError('没有实际答错的小问，不能采用整题需复习判断')


def adopt_model_evaluation(
    connection: sqlite3.Connection,
    attempt_id: str,
    payload: dict[str, Any],
    allowed_reference_ids: set[str],
    created_at: datetime,
    expected_adoption: str | None = None,
    protect_adoption: bool = False,
    model_id: str | None = None,
    *,
    frozen_input: dict | None = None,
    reference_available: bool = False,
) -> str:
    validate_evaluation(payload, allowed_reference_ids)
    guided = bool(frozen_input and frozen_input.get('theory_design_format') == 1)
    if guided:
        validate_guided_evaluation(payload, allowed_reference_ids, frozen_input, reference_available)
        payload = {**payload, 'theory_design_format': 1}
    evaluation_id = adopt_theory_evaluation(
        connection,
        attempt_id,
        str(payload["verdict"]),
        created_at.astimezone(UTC),
        expected_adoption=expected_adoption,
        protect_adoption=protect_adoption,
        raw_json=json.dumps(payload, ensure_ascii=False),
        model_id=model_id,
        rubric_version=GUIDED_RUBRIC if guided else 'v1',
    )
    return evaluation_id
