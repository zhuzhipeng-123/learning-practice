"""Validate generated theory exercises and keep learner-visible content separate."""
import hashlib
import json
import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Annotated, Literal
from unicodedata import normalize

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints

from app.learning.theory_design_guide import SCOPED_DESIGN_CONTEXT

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


class TheoryQuestionFitError(TheoryWordingCorrection):
    """Retry with a single grounded question when the draft repeatedly overreaches."""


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
    if topic_label(title):
        return True
    return (bool(re.fullmatch(r'[一-龥A-Za-z0-9 +.·/-]{2,24}', title))
            and bool(re.search(r'[一-龥]', title))
            and not re.search(r'什么|有啥|怎么|如何|哪些|有何|为何|为啥|是否|能否|区别|差异|异同|对比|优缺点|'
                              r'原理|定义|流程|步骤|影响|条件|方法|'
                              r'^(?:请)?(?:介绍|说明|解释|比较|列举|分析|设计|计算)', title))


def question_before_answer(text: str) -> str | None:
    match = re.fullmatch(r'(.*(?:为什么|为何|为啥)[^（）()\n]*)[（(]\s*(?:因为|否则|原因是|答案\s*[是：:])'
                         r'[^（）()\n]+[）)]\s*[？?。]?\s*', text.strip())
    if match:
        return match[1].strip()
    definition = re.fullmatch(
        r'((?:什么是|什么叫|何谓)[^，,。！？?\n]+)[，,]\s*(?:也就是|即是|答案(?:是|为|[：:]))'
        r'\s*[^？?。\n]+[？?。]?\s*', text.strip(),
    )
    return definition[1].strip() if definition else None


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


class DesignCondition(StrictRecord):
    text: Annotated[str, Field(max_length=200), AfterValidator(nonblank_text)]
    source_quote: RequiredText


class DesignPart(StrictRecord):
    key: PartKey
    question: Annotated[str, Field(max_length=4000), AfterValidator(nonblank_text)]
    source_points: Annotated[list[RequiredText], Field(min_length=1, max_length=16)]
    evidence_refs: Annotated[list[RequiredText], Field(max_length=64)]
    clarification: ShortText
    hint: ShortText
    explanation: Annotated[str, Field(max_length=6000), AfterValidator(nonblank_text)]
    conditions: Annotated[list[DesignCondition], Field(max_length=4)] | None = None
    answer_quotes: Annotated[list[RequiredText], Field(max_length=8)] = Field(default_factory=list)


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
    hint_safe: CheckResult = 'unknown'
    conditions_preserved: CheckResult = 'unknown'
    source_quotes: Annotated[list[RequiredText], Field(max_length=8)] = Field(default_factory=list)
    answer_refs: Annotated[list[Annotated[int, Field(ge=1, le=8)]], Field(max_length=8)] = Field(default_factory=list)
    issues: IssueList

    def checks_passed(self) -> bool:
        checks = (self.clarity, self.question_answer_match, self.source_support,
                  self.factual_consistency, self.no_answer_leak)
        return all(check == 'pass' for check in checks)

    def passed(self) -> bool:
        return self.checks_passed() and not self.issues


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
        reason = '原题只有主题名，没有明确作答任务；请依据参考写成完整问句'
        if candidate.action == 'keep':
            raise TheoryQuestionFitError(reason)
        raise TheoryWordingCorrection(reason)
    if ((candidate.action == 'keep' and question_before_answer(original_question))
            or any(question_before_answer(part.question) for part in candidate.parts)):
        raise TheoryWordingCorrection('原题题面已给出答案，请去掉答案后再整理')
    if candidate.action == 'keep':
        if not candidate.parts:
            return candidate
        if candidate.shared_context.strip() or len(candidate.parts) != 1 or candidate.parts[0].question != original_question:
            raise TheoryDesignError('保留原题时须沿用原题内容')
    if text_only and (candidate.claimed_coverage != 'partial' or not candidate.scope_note.strip()):
        raise TheoryWordingCorrection('图文混合题只能采用文字支持的问法，标明局部范围，不能依赖图示')
    expected = range(2, MAX_PARTS + 1) if candidate.action == 'split' else (1,)
    if len(candidate.parts) not in expected:
        raise TheoryWordingCorrection('整理方式与小问数量不一致')
    for index, part in enumerate(candidate.parts, start=1):
        if part.key != f'p{index}':
            raise TheoryDesignError('小问编号必须唯一且按顺序排列')
        if not set(part.evidence_refs) <= reference_ids:
            raise TheoryWordingCorrection('引用了本次题目未提供的参考来源，只能使用输入 reference_ids 中的原值')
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


def _evidence_text(text):
    return re.sub(r'\s+', '', normalize('NFKC', text)).casefold()


def _frozen_source_texts(context):
    sources = [context['reference']]
    if correction := context.get('reference_correction'):
        sources.append(correction['content'])
    return sources


def reference_excerpt_options(context):
    """Offer short frozen references as numbered passages without duplicating large inputs."""
    sources = _frozen_source_texts(context)
    if sum(map(len, sources)) > 2400:
        return {}
    excerpts = list(dict.fromkeys(
        part.strip() for source in sources for part in re.findall(r'[^。！？；\n]+[。！？；]?', source)
        if part.strip()
    ))
    if len(excerpts) > 32 or any(len(part) > 1500 for part in excerpts):
        return {}
    return {str(index): part for index, part in enumerate(excerpts, 1)}


def _verify_quotes(quotes, sources, message):
    normalized = [_evidence_text(quote) for quote in quotes]
    if not normalized or any(not quote or not any(quote in source for source in sources) for quote in normalized):
        raise TheoryDesignError(message)
    return normalized


def _restore_answer_excerpt(quote, source_texts):
    quote = quote.strip()
    if any(quote in source for source in source_texts):
        return quote
    normalized = _evidence_text(quote)
    if not normalized:
        return None
    # Restore the exact original passage when the model retypes punctuation, case,
    # or repeats the subject before an otherwise recognizable fragment.
    max_trim = min(8, len(normalized) // 5, len(normalized) - 12)
    sentences = list(dict.fromkeys(
        part.strip() for source in source_texts
        for part in re.findall(r'[^。\n；;]+[。；;]?', source) if len(part.strip()) <= 1500
    ))
    indexed = [(part, _evidence_text(part)) for part in sentences]
    for trim in range(max(0, max_trim) + 1):
        prefix = normalized[:-trim] if trim else normalized
        suffix = normalized[trim:]
        matches = [part for part, value in indexed if prefix in value or suffix in value]
        if matches:
            return matches[0] if len(matches) == 1 else None
    return None


def _conflicting_conditions(conditions, question):
    # These are direct contradictions about the same value, not mere condition repetition.
    question = _evidence_text(question)
    for condition in conditions:
        if '相同' in condition:
            opposite = condition.replace('相同', '不同')
            if opposite in conditions or opposite in question:
                return True
            subject = condition.removeprefix('相同') if condition.startswith('相同') else ''
            if subject and any(subject + suffix in question for suffix in ('发生变化', '不同')):
                return True
    return False


def _missing_retry_condition(question, excerpts):
    question = _evidence_text(question)
    answer = _evidence_text(' '.join(excerpts))
    if '幂等' not in question + answer or not re.search(
        r'(?:相同|不同|改用)(?:的)?(?:请求内容|负载|载荷)|'
        r'(?:请求内容|负载|载荷).{0,8}(?:相同|不同|变化|变更|与首次)', question
    ):
        return ''
    key = r'(?:同一(?:个)?|同个|相同(?:的)?|原(?:有|先)?)(?:幂等)?键|(?:幂等)?键相同'
    user = r'(?:同一(?:个)?|同个|相同(?:的)?)(?:用户|客户端|调用方)|(?:用户|客户端|调用方)相同'
    if re.search(key, answer) and not re.search(key, question):
        return '同一个幂等键'
    if re.search(user, answer) and not re.search(user, question):
        return '同一用户或调用方'
    return ''


def _states_the_mechanism(question, excerpts):
    asks_unnamed_method = re.match(r'哪(?:一)?(?:种|类)[^，,。！？?]{0,10}(?:方法|做法|技术|模型)', question) and all(
        re.match(r'另一(?:类|种)(?:方法|做法|技术|模型)', quote) for quote in excerpts
    )
    asks_mechanism = re.search(r'技术路径|核心机制|实现机制|工作机制|匹配机制|(?:工作|实现)原理|怎样实现|怎么实现', question)
    if not (asks_mechanism or asks_unnamed_method):
        return False
    wording = re.sub(r'\W+', '', _evidence_text(question))
    for excerpt in excerpts:
        answer = re.sub(r'\W+', '', _evidence_text(excerpt))
        overlap = SequenceMatcher(None, wording, answer, autojunk=False).find_longest_match()
        shared = wording[overlap.a:overlap.a + overlap.size]
        if overlap.size >= 10 and re.search(r'编码|投影|映射|转换|复用|共享|匹配|淘汰|写入|合并', shared):
            return True
    return False


def straightforward_question(text: str) -> bool:
    text = text.strip()
    if question_before_answer(text):
        return False
    return bool(
        re.fullmatch(r'(?:什么是|什么叫|何谓)[^？?。！？!（）()\n]{2,60}[？?。]?', text)
        or re.fullmatch(r'(?:当|在|如果|若)[^，,。！？?（）()\n]{3,60}[，,][^。！？?（）()\n]*?应如何'
                        r'[^。！？?（）()\n]{2,60}[？?。]?', text)
        or re.fullmatch(r'(?:当|在|如果|若)[^。！？?（）()\n]{0,64}\d[^。！？?（）()\n]*[，,]'
                        r'[^。！？?（）()\n]{0,48}\d[^。！？?（）()\n]*[，,][^，,。！？?（）()\n]{1,32}'
                        r'(?:是多少|为多少)[？?。]?', text)
        or re.fullmatch(r'[^。！？?（）()\n]{1,45}(?:与|和|及)[^。！？?（）()\n]{1,45}'
                        r'(?:有(?:什么|何|啥)区别|有什么不同|有什么差异)[？?。]?', text)
    )


def visual_reading_gap(context: dict) -> bool:
    if context.get('reference_scope') != 'text_only' or not re.search(r'图|曲线', context['question']):
        return False
    missing = re.findall(r'(?:未(?:提供|记载|记录|说明|给出)|没有(?:给出|记录)|缺少)[^。；\n]*', context['reference'])
    readings = ('拐点', '峰值', '谷值', '交点', '读数', '具体数值', '斜率', '最高点', '最低点')
    return any(reading in context['question'] and any(reading in item for item in missing) for reading in readings)


def _assemble_part(part, context, source_texts, sources, condition_sources):
    if part.conditions is None:
        raise TheoryWordingCorrection(f'{part.key} 缺少作答条件列表。没有必要条件时填空数组')
    try:
        excerpts = [_restore_answer_excerpt(quote, source_texts) for quote in part.answer_quotes]
        if not excerpts or any(excerpt is None for excerpt in excerpts):
            raise TheoryDesignError(f'{part.key} 的讲解依据必须摘自冻结参考原文')
        for condition in part.conditions:
            _verify_quotes([condition.source_quote], condition_sources, f'{part.key} 的作答条件缺少可查的原文')
    except TheoryDesignError as error:
        raise TheoryWordingCorrection(str(error)) from error
    wording = part.question.strip()
    supplied_method = re.search(r'如何(?:利用|使用|通过)([^，,？?。]+?)(?:防止|避免|实现|保证|减少|缓解)', wording)
    if supplied_method and len(excerpts) == 1:
        method = _evidence_text(supplied_method[1]).removesuffix('机制')
        action = re.split(r'[，,；;。]', _evidence_text(excerpts[0]), maxsplit=1)[0]
        if len(method) >= 5 and action in {method, '以' + method, '用' + method, '使用' + method, '其次以' + method}:
            raise TheoryQuestionFitError(f'{part.key} 题干已交代方法，原文没有说明其实现细节')
    clauses = re.split(r'以及|另外|并且|；|;', wording)
    prompts = sum(bool(re.search(r'什么|哪些|如何|怎样|怎么|为何|有何|多少', clause)) for clause in clauses)
    if prompts > 1 or re.search(r'[？?]\s*[^。！!？?\s]', wording) or len(re.findall(r'[？?]', wording)) > 1:
        raise TheoryQuestionFitError(f'{part.key} 包含多个作答任务，请保留一个任务或拆分')
    if re.search(r'[。\n].+[？?]$', wording.rstrip('。'), flags=re.DOTALL):
        raise TheoryQuestionFitError(f'{part.key} 的独立背景句可能提前给答案，请仅保留实际问句')
    premise, *rest = re.split(r'[，,；;：:]', wording, maxsplit=1)
    if (rest and re.search(r'(?:分为|划分为|分成|共有|有(?:且只有)?|包含|包括)'
                          r'(?:仅|共|一共)?[一二两三四五六七八九十0-9]+大类', premise)
            and not any(_evidence_text(premise) in source for source in condition_sources)):
        raise TheoryQuestionFitError(f'{part.key} 的题干把参考中的例子说成了完整分类，请按材料限定范围')
    priority = re.search(r'哪[一二两三四五六七八九十0-9]+(?:个|种|项)(?:主要|核心)(?:操作|机制|路径|方法|策略)', wording)
    if (priority and _needs_question(context.get('question', ''))
            and not any(re.search(r'主要|核心', source) for source in sources)):
        raise TheoryQuestionFitError(f'{part.key} 的参考只举了部分做法，不能预设它们是该主题的主要做法')
    if (re.search(r'为什么|为何|为啥|原因是什么', wording)
            and not any(re.search(r'因为|由于|导致|所以|因此|从而|避免|降低|以防|以免|否则|为了解决|用于缓解', quote)
                        for quote in excerpts)):
        raise TheoryQuestionFitError(f'{part.key} 的原文没有解释原因，请改问现象、作用或区别')
    if (re.search(r'(?:有何|有什么|有哪些)(?:主要)?(?:区别|差异|不同)|(?:区别|差异)是什么', wording)
            and all(re.fullmatch(r'[^，,；;。！？]+(?:是|属于)(?:两个|两项|两种)?(?:不同|独立)的?'
                                 r'(?:任务|概念|操作|过程|方式|机制)[。.]?', quote) for quote in excerpts)):
        raise TheoryQuestionFitError(f'{part.key} 的原文只说两者不同，没有说明区别')
    condition_texts = [_evidence_text(condition.text) for condition in part.conditions]
    if _states_the_mechanism(wording, excerpts):
        raise TheoryQuestionFitError(f'{part.key} 的题干已描述要回忆的机制，去掉该操作的描述或改问资料支持的应用')
    if _conflicting_conditions(condition_texts, wording):
        raise TheoryQuestionFitError(f'{part.key} 的作答条件与其他分支冲突，请保留共同前提或拆分')
    conditions = '；'.join(condition.text.strip().rstrip('。；') for condition in part.conditions)
    question = f'作答条件：{conditions}。\n{wording}' if conditions else wording
    if condition := _missing_retry_condition(question, excerpts):
        raise TheoryQuestionFitError(f'{part.key} 比较请求内容时缺少共同前提：{condition}')
    excerpts = list(dict.fromkeys(excerpts))
    explanation = '讲解依据（冻结参考摘录）\n' + '\n'.join(f'{index}. {quote}' for index, quote in enumerate(excerpts, 1))
    if len(question) > 4000 or len(explanation) > 6000:
        raise TheoryWordingCorrection(f'{part.key} 的题干或讲解依据过长，请只保留必要内容')
    return part.model_copy(update={'question': question, 'explanation': explanation, 'answer_quotes': excerpts})


def assemble_wording(candidate: DesignCandidate, context: dict) -> DesignCandidate:
    """Project a draft to the exact questions and guidance the learner will receive."""
    if not context.get('structured_wording') or candidate.action in {'keep', 'insufficient'}:
        return candidate
    if (candidate.action == 'clarify' and not candidate.parts[0].conditions
            and _evidence_text(candidate.parts[0].question).rstrip('。?') == _evidence_text(context.get('question', '')).rstrip('。?')):
        return candidate.model_copy(update={'action': 'keep', 'parts': [], 'shared_context': '', 'scope_note': ''})
    source_texts = _frozen_source_texts(context)
    sources = [_evidence_text(source) for source in source_texts]
    condition_sources = [*sources, *(_evidence_text(context.get(key, '')) for key in ('question', 'category_path'))]
    parts = []
    rejected = []
    for part in candidate.parts:
        try:
            parts.append(_assemble_part(part, context, source_texts, sources, condition_sources))
        except TheoryQuestionFitError as error:
            if candidate.action != 'split' or context.get('design_context_version') != SCOPED_DESIGN_CONTEXT:
                raise
            rejected.append(error)
    if rejected and not parts:
        raise rejected[0]
    updates = {'shared_context': '', 'parts': parts}
    if rejected:
        updates.update(
            action='split' if len(parts) > 1 else 'clarify',
            claimed_coverage='partial',
            scope_note='仅覆盖通过参考核验的部分考点。',
            parts=[part.model_copy(update={'key': f'p{index}'}) for index, part in enumerate(parts, 1)],
        )
    return candidate.model_copy(update=updates)


def review_candidate(candidate: DesignCandidate, payload, *, context=None) -> ReviewedDesign:
    review = validate_review(candidate, payload)
    checks = {part.part_key: part for part in review.parts}
    if candidate.action == 'insufficient' or review.coverage == 'unknown':
        raise TheoryDesignError('资料不足以确定练习范围')
    if candidate.issues or review.group_issues or any(not part.passed() for part in review.parts):
        raise TheoryDesignError('问法与讲解未通过独立核对')
    evidence_review = context and context.get('evidence_review')
    limited_coverage = evidence_review and (
        (context.get('reference_scope') == 'text_only' and context.get('structured_wording'))
        or (context.get('reference_scope') != 'text_only' and _needs_question(context['question']))
    )
    coverage = review.coverage
    scoped = evidence_review and context.get('design_context_version') == SCOPED_DESIGN_CONTEXT
    if scoped:
        limited_coverage = limited_coverage or bool(
            re.search(r'有哪些|有哪几种|包括哪些', context['question'])
            and re.search(r'只覆盖|仅覆盖|只讨论|仅讨论', context['reference'])
            and re.search(r'未涵盖|未覆盖|未讨论', context['reference'])
        )
        if coverage == 'full' and review.uncovered_points:
            coverage = 'partial'
    if evidence_review:
        sources = [_evidence_text(source) for source in _frozen_source_texts(context)]
        visible = [_evidence_text(candidate.shared_context), *(_evidence_text(part.question) for part in candidate.parts)]
        for part_key, check in checks.items():
            if check.conditions_preserved != 'pass':
                raise TheoryDesignError(f'{part_key} 缺少关键作答条件的确认')
            if context.get('structured_wording'):
                part = next(part for part in candidate.parts if part.key == part_key)
                if sorted(check.answer_refs) != list(range(1, len(part.answer_quotes) + 1)):
                    raise TheoryDesignError(f'{part_key} 核对未逐条覆盖实际展示的讲解摘录')
                quotes = _verify_quotes(part.answer_quotes, sources, f'{part_key} 的讲解摘录找不到冻结来源')
            else:
                quotes = _verify_quotes(check.source_quotes, sources, f'{part_key} 缺少可在冻结参考中找到的答案原文')
            if any(len(quote) >= 10 and any(quote in field for field in visible) for quote in quotes):
                raise TheoryDesignError(f'{part_key} 的答案依据原文已出现在学习者可见内容中')
    if coverage == 'full' and (
        review.uncovered_points or (candidate.claimed_coverage != 'full' and not limited_coverage)
    ):
        raise TheoryDesignError('整题覆盖结论与实际范围不一致')
    scope_note = candidate.scope_note
    if limited_coverage and context.get('design_context_version') == SCOPED_DESIGN_CONTEXT and not scope_note.strip():
        scope_note = '仅覆盖通过参考核验的部分考点。'
    if coverage == 'partial' and (not scope_note.strip() or not review.uncovered_points):
        raise TheoryDesignError('局部练习须说明本次范围和未覆盖的考点')
    public = {'format_version': FORMAT_VERSION, 'shared_context': candidate.shared_context,
              'scope_note': scope_note,
              'parts': [part.model_dump(include={'key', 'question'}) for part in candidate.parts]}
    private = {'parts': [
        {**part.model_dump(include={'key', 'clarification', 'hint', 'explanation'}),
         'clarification_safe': bool(part.clarification.strip()) and checks[part.key].clarification_safe == 'pass',
         'hint': part.hint if not scoped or checks[part.key].hint_safe == 'pass' else ''}
        for part in candidate.parts
    ]}
    return ReviewedDesign(public, private, 'partial' if limited_coverage else coverage)
