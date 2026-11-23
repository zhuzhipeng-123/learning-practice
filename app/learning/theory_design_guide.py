"""Read the canonical writing guide and attach its exact revision to a model request."""
import hashlib
import json
import re
from dataclasses import dataclass
from importlib.resources import files

from app.config import PROJECT_ROOT
from app.core.model_budget import ModelInputError, require_input_budget

_PROMPT_SECTIONS = {'theory_question_design': '模型执行规则：生成', 'theory_design_review': '模型执行规则：核对'}
DESIGN_PURPOSES = set(_PROMPT_SECTIONS)
SCOPED_DESIGN_CONTEXT = 2
GUIDE_FILENAME = 'theory-question-design.md'
GUIDE_BYTE_LIMIT = 64_000
VERSION_PATTERN = re.compile(r'^版本：(\d{4}-\d{2}-\d{2})。', re.MULTILINE)


@dataclass(frozen=True)
class DesignGuide:
    version: str
    sha256: str
    text: str

    @classmethod
    def from_bytes(cls, data: bytes):
        if len(data) > GUIDE_BYTE_LIMIT:
            raise ModelInputError('八股出题规范超过单次大小限制')
        try:
            text = data.decode('utf-8')
        except UnicodeError as error:
            raise ModelInputError('八股出题规范须使用 UTF-8 编码') from error
        version = VERSION_PATTERN.search(text)
        if not version or not text[version.end():].partition('\n')[2].strip():
            raise ModelInputError('八股出题规范缺少版本或正文')
        return cls(version[1], hashlib.sha256(data).hexdigest(), text)

    @classmethod
    def from_config(cls, config):
        try:
            guide = cls.from_bytes(config['design_guide_text'].encode('utf-8'))
            if guide.version == config['design_guide_version'] and guide.sha256 == config['design_guide_sha256']:
                return guide
        except (KeyError, TypeError, AttributeError, UnicodeError) as error:
            raise ModelInputError('原出题请求的规范快照不完整') from error
        raise ModelInputError('原出题请求的规范快照与校验值不符')


def load_design_guide() -> DesignGuide:
    if (PROJECT_ROOT / 'pyproject.toml').is_file():
        path = PROJECT_ROOT / 'docs' / GUIDE_FILENAME
    else:
        path = files('app.learning').joinpath('resources', GUIDE_FILENAME)
    try:
        with path.open('rb') as source:
            return DesignGuide.from_bytes(source.read(GUIDE_BYTE_LIMIT + 1))
    except OSError as error:
        raise ModelInputError('找不到八股出题规范，暂用原题') from error


def require_design_budget(system_prompt, user_input):
    require_input_budget([
        {'role': 'system', 'content': system_prompt},
        {'role': 'user', 'content': json.dumps(user_input, ensure_ascii=False)},
    ])


def design_model_input(purpose, context):
    if context.get('design_context_version') != SCOPED_DESIGN_CONTEXT:
        return context
    data = {key: context[key] for key in ('question', 'category_path', 'reference', 'reference_scope') if key in context}
    data['structured_wording'] = True
    if purpose == 'theory_design_review':
        data['evidence_review'] = True
    if correction := context.get('reference_correction'):
        data['reference_correction'] = {'content': correction['content']}
    if purpose == 'theory_question_design':
        if excerpts := context.get('reference_excerpt_options'):
            data['reference_excerpt_options'] = excerpts
    else:
        view = context['learner_view']
        parts = context['candidate']['parts']
        data['learner_view'] = {
            'shared_context': view['shared_context'],
            'questions': {part['key']: question for part, question in zip(parts, view['questions'], strict=True)},
        }
        data['answer_view'] = context['answer_view']
        clarifications = {part['key']: part['clarification'] for part in parts if part['clarification']}
        if clarifications:
            data['optional_clarification'] = clarifications
        hints = {part['key']: part['hint'] for part in parts if part['hint']}
        if hints:
            data['optional_hint'] = hints
    return data


def attach_design_guide(config, user_input, guide: DesignGuide, *, purpose=None) -> dict:
    text = guide.text
    if purpose and user_input.get('design_context_version') == SCOPED_DESIGN_CONTEXT:
        heading = '\n## ' + _PROMPT_SECTIONS[purpose] + '\n'
        text = text.replace('\r\n', '\n').partition(heading)[2].partition('\n## ')[0].strip()
        if not text:
            raise ModelInputError('八股出题规范缺少当前环节的执行规则，暂用原题')
    system_prompt = config['system_prompt'] + '\n\n《八股题意整理规范》\n' + text
    require_design_budget(system_prompt, design_model_input(purpose, user_input) if purpose else user_input)
    return {**config, 'system_prompt': system_prompt, 'design_guide_version': guide.version,
            'design_guide_sha256': guide.sha256, 'design_guide_text': guide.text}
