"""Validate generated theory exercises and keep learner-visible content separate."""
import hashlib
import json
import re
from dataclasses import dataclass
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints

MAX_PARTS = 8
FORMAT_VERSION = 1
Coverage = Literal['full', 'partial', 'unknown']
CheckResult = Literal['pass', 'fail', 'unknown']
VersionOne = Annotated[int, Field(ge=FORMAT_VERSION, le=FORMAT_VERSION)]
PartKey = Annotated[str, StringConstraints(pattern=rf'^p[1-{MAX_PARTS}]$')]


class TheoryDesignError(ValueError):
    """A safe reason why the exercise or submitted part data could not be used."""


class TheoryWordingCorrection(TheoryDesignError):
    """The model can correct its choice or question count in one revision."""


def topic_label(text: str) -> str | None:
    title = re.sub(r'^#{1,6}\s+', '', text.strip())
    if not 2 <= len(title) <= 60 or title.split()[0] in {'Explain', 'Describe', 'Compare', 'What', 'How', 'Why', 'Define', 'List', 'Name'}:
        return None
    if re.fullmatch(r'[A-Z][A-Z0-9]+(?:[-.+][A-Z0-9]+)*', title) or re.fullmatch(
        r'[A-Z][A-Za-z0-9.+-]*(?: [A-Z][A-Za-z0-9.+-]*){1,3}', title
    ):
        return title
    return None


def topic_question(text: str) -> str | None:
    title = topic_label(text)
    return f'请用自己的话说明什么是 {title}。' if title else None


def _needs_question(text: str) -> bool:
    title = re.sub(r'^#{1,6}\s+', '', text.strip())
    return bool(topic_label(title) or (
        re.fullmatch(r'(?:各种|各类)[一-龥A-Za-z0-9]{2,18}', title)
        and not re.search(r'什么|怎么|如何|哪些|有何|为何|介绍|说明|解释|比较|区别|优缺点', title)
    ))


def valid_text(value: str) -> str:
    if '\x00' in value or any(0xD800 <= ord(char) <= 0xDFFF for char in value):
        raise TheoryDesignError('文本包含无法保存的字符')
    return value


def nonblank_text(value: str) -> str:
    if not value.strip():
        raise TheoryDesignError('需要填写内容')
    return valid_text(value)


class StrictRecord(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)


ShortText = Annotated[str, Field(max_length=1500), AfterValidator(valid_text)]
RequiredText = Annotated[str, Field(max_length=1500), AfterValidator(nonblank_text)]
IssueList = Annotated[list[RequiredText], Field(max_length=16)]


class DesignPart(StrictRecord):
    key: PartKey
    question: Annotated[str, Field(max_length=4000), AfterValidator(nonblank_text)]
    source_points: Annotated[list[RequiredText], Field(min_length=1, max_length=16)]
    evidence_refs: Annotated[list[RequiredText], Field(max_length=64)]
    clarification: ShortText
    hint: ShortText
    explanation: Annotated[str, Field(max_length=6000), AfterValidator(nonblank_text)]


class DesignCandidate(StrictRecord):
    format_version: VersionOne
    action: Literal['keep', 'clarify', 'split', 'insufficient']
    shared_context: ShortText
    scope_note: ShortText
    claimed_coverage: Coverage
    parts: Annotated[list[DesignPart], Field(max_length=MAX_PARTS)]
    issues: IssueList


class PartCheck(StrictRecord):
    part_key: PartKey
    clarity: CheckResult
    question_answer_match: CheckResult
    source_support: CheckResult
    factual_consistency: CheckResult
    no_answer_leak: CheckResult
    clarification_safe: CheckResult
    issues: IssueList

    def passed(self) -> bool:
        checks = (self.clarity, self.question_answer_match, self.source_support,
                  self.factual_consistency, self.no_answer_leak)
        return all(check == 'pass' for check in checks) and not self.issues


class DesignReview(StrictRecord):
    format_version: VersionOne
    coverage: Coverage
    uncovered_points: IssueList
    group_issues: IssueList
    parts: Annotated[list[PartCheck], Field(max_length=MAX_PARTS)]


def validate_candidate(payload, *, original_question: str, reference_ids: set[str],
                       text_only: bool = False) -> DesignCandidate:
    candidate = DesignCandidate.model_validate(payload)
    if candidate.action == 'insufficient':
        if not candidate.issues or candidate.claimed_coverage != 'unknown':
            raise TheoryDesignError('资料不足时须说明缺口')
        return candidate
    if _needs_question(original_question) and (
        candidate.action == 'keep' or any(_needs_question(part.question) for part in candidate.parts)
    ):
        raise TheoryWordingCorrection('原题只有主题名，没有明确作答任务；请依据参考写成完整问句')
    if candidate.action == 'keep':
        if candidate.shared_context.strip() or (not candidate.parts and candidate.scope_note.strip()) or (
            candidate.parts and (len(candidate.parts) != 1 or candidate.parts[0].question != original_question)
        ):
            raise TheoryDesignError('保留原题时须沿用原题内容')
        if not candidate.parts:
            return candidate
    if text_only and (candidate.claimed_coverage != 'partial' or not candidate.scope_note.strip()):
        raise TheoryWordingCorrection('图文混合题只能采用文字支持的问法，标明局部范围，不能依赖图示')
    expected = range(2, MAX_PARTS + 1) if candidate.action == 'split' else (1,)
    if len(candidate.parts) not in expected:
        raise TheoryWordingCorrection('整理方式与小问数量不一致')
    for index, part in enumerate(candidate.parts, start=1):
        if part.key != f'p{index}':
            raise TheoryDesignError('小问编号必须唯一且按顺序排列')
        if not set(part.evidence_refs) <= reference_ids:
            raise TheoryDesignError('引用了本次题目未提供的参考来源')
    unique_questions = {' '.join(part.question.split()).casefold() for part in candidate.parts}
    if len(unique_questions) != len(candidate.parts):
        raise TheoryDesignError('存在重复的小问')
    return candidate


@dataclass(frozen=True)
class ReviewedDesign:
    public: dict
    private: dict
    coverage: Coverage

    @property
    def output_hash(self) -> str:
        return design_output_hash(self.public, self.private, self.coverage)


def design_output_hash(public, private, coverage) -> str:
    raw = json.dumps([public, private, coverage], ensure_ascii=False,
                     sort_keys=True, separators=(',', ':')).encode('utf-8')
    return hashlib.sha256(raw).hexdigest()


def validate_review(candidate: DesignCandidate, payload) -> DesignReview:
    review = DesignReview.model_validate(payload)
    keys = {part.part_key for part in review.parts}
    if len(keys) != len(review.parts) or keys != {part.key for part in candidate.parts}:
        raise TheoryDesignError('独立核对须逐项覆盖本次所有小问')
    return review


def review_candidate(candidate: DesignCandidate, payload) -> ReviewedDesign:
    review = validate_review(candidate, payload)
    checks = {part.part_key: part for part in review.parts}
    if candidate.action == 'insufficient' or review.coverage == 'unknown':
        raise TheoryDesignError('资料不足以确定练习范围')
    if candidate.issues or review.group_issues or any(not part.passed() for part in review.parts):
        raise TheoryDesignError('问法与讲解未通过独立核对')
    if review.coverage == 'full' and (
        review.uncovered_points or candidate.claimed_coverage != 'full'
    ):
        raise TheoryDesignError('整题覆盖结论与实际范围不一致')
    if review.coverage == 'partial' and (not candidate.scope_note.strip() or not review.uncovered_points):
        raise TheoryDesignError('局部练习须说明本次范围和未覆盖的考点')
    public = {'format_version': FORMAT_VERSION, 'shared_context': candidate.shared_context,
              'scope_note': candidate.scope_note,
              'parts': [part.model_dump(include={'key', 'question'}) for part in candidate.parts]}
    private = {'parts': [
        {**part.model_dump(include={'key', 'clarification', 'hint', 'explanation'}),
         'clarification_safe': bool(part.clarification.strip()) and checks[part.key].clarification_safe == 'pass'}
        for part in candidate.parts
    ]}
    return ReviewedDesign(public, private, review.coverage)
