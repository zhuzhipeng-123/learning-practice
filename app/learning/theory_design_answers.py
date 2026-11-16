"""Validate part answers before saving them or projecting them to one attempt."""
from typing import Annotated, Literal

from pydantic import AfterValidator, Field

from app.learning.theory_design_contract import (
    MAX_PARTS,
    PartKey,
    StrictRecord,
    TheoryDesignError,
    valid_text,
)

MAX_ANSWER_LENGTH = 30_000
MAX_NOTE_LENGTH = 20_000


class PartAnswer(StrictRecord):
    part_key: PartKey
    state: Literal['unanswered', 'answered', 'unable']
    answer_text: Annotated[str, Field(max_length=MAX_ANSWER_LENGTH), AfterValidator(valid_text)]


class DesignProgress(StrictRecord):
    answers: Annotated[list[PartAnswer], Field(min_length=1, max_length=MAX_PARTS)]
    note: Annotated[str, Field(max_length=MAX_NOTE_LENGTH), AfterValidator(valid_text)]


def validate_progress(payload, part_keys, *, final=False) -> tuple[DesignProgress, str | None]:
    """Validate the whole answer vector and order it by the frozen question."""
    progress = DesignProgress.model_validate(payload)
    by_key = {answer.part_key: answer for answer in progress.answers}
    if len(by_key) != len(progress.answers) or by_key.keys() != set(part_keys):
        raise TheoryDesignError('回答的小问与本次题目不一致')
    ordered = [by_key[key] for key in part_keys]
    formatted = format_answer(ordered, final=final)
    return DesignProgress(answers=ordered, note=progress.note), formatted


def format_answer(answers: list[PartAnswer], *, final: bool) -> str | None:
    sections, has_answer = [], False
    for index, answer in enumerate(answers, start=1):
        if answer.state == 'answered':
            if not answer.answer_text.strip():
                raise TheoryDesignError(f'请填写小问 {index} 的回答')
            sections.append(f'[小问 {index}·用户回答]\n{answer.answer_text}')
            has_answer = True
            continue
        if answer.answer_text:
            raise TheoryDesignError(f'小问 {index} 的回答状态与正文不一致')
        if answer.state == 'unable':
            sections.append(f'[小问 {index}·明确不会]')
        elif final:
            raise TheoryDesignError(f'小问 {index} 还未作答')
    if not has_answer:
        return None
    formatted = '\n\n'.join(sections)
    if len(formatted) > MAX_ANSWER_LENGTH:
        raise TheoryDesignError(f'整题回答合计最多 {MAX_ANSWER_LENGTH} 个字符')
    return formatted
