"""Knowledge interview entrypoints and their explicit model policies."""
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from app.core.model_jobs import ModelJobError
from app.core.model_json import parse_model_json
from app.core.plugin_api import PluginSpec
from app.core.plugin_runtime import require_plugin
from app.learning.generated_pairs import validate_pair
from app.learning.interview import add_turn
from app.learning.learning_clock import local_date
from app.learning.reflections import mark_model_reflections_stale
from app.plugins.knowledge_interview.api import router
from app.plugins.knowledge_interview.context import interview_context
from app.plugins.knowledge_interview.interview_feedback import checked_feedback, render_feedback
from app.plugins.knowledge_interview.interview_review import validate_review_preview
from app.plugins.knowledge_interview.interview_setup import (
    validate_preparation,
)
from app.plugins.knowledge_interview.model_api import router as model_router
from app.plugins.knowledge_interview.pages import configure_pages
from app.storage.ids import new_id
from app.storage.transactions import transaction


@dataclass(frozen=True)
class KnowledgeInterviewAPI:
    @staticmethod
    def start(connection, question_id, request_key, job_focus=''):
        require_plugin(connection, 'knowledge_interview')
        from app.plugins.knowledge_interview.interview_setup import prepare_interview
        return prepare_interview(connection, question_id, '', job_focus, request_key)


class InterviewModel:
    def __init__(self, purpose, assessment):
        self.purpose, self.assessment = purpose, assessment

    def request_key(self, target, request_key, revision):
        return f'{target}:{revision}' if self.purpose == 'interview_followup' and revision is not None else request_key

    def ensure_available(self, connection):
        if self.purpose != 'interview_feedback':
            require_plugin(connection, 'assessment')
            if self.assessment is None:
                raise ModelJobError('问答核对模块未启用，请启用后再生成；已保存的回答保留')

    def prepare(self, connection, target):
        return interview_context(connection, target, self.purpose)

    def raw_completion(self, config):
        return self.purpose == 'interview_feedback' and not config.get('feedback_format')

    def candidate_pairs(self, context, value):
        purpose = self.purpose
        if purpose == 'interview_preparation' and context['mode'] == 'suggest':
            return []
        if purpose == 'interview_preparation':
            validate_preparation(context, value)
        if purpose == 'interview_reference':
            if not isinstance(value, dict):
                raise ModelJobError('模型没有返回参考答案，未采用结果')
            value = {**value, 'question': context['question']}
        field = 'prompt' if purpose == 'interview_review' else 'question'
        validate_pair(value, field)
        return [{'id': 'question', 'question': value[field], 'reference_text': value['reference_text'],
                 'question_type': context.get('question_type', 'theory'),
                 'scope': context.get('direction') or context.get('job_focus') or context.get('main_question') or context.get('question', ''),
                 'source_context': {key: value for key, value in context.items()
                                    if key not in {'reference', 'source_reference', 'selected_reference'}}}]

    def check_reply(self, connection, context, reply, config, model, job_id, execution_id, messages):
        if self.purpose == 'interview_feedback':
            return (checked_feedback(connection, context, reply, config, model, job_id, execution_id, messages)
                    if context.get('feedback_format') else reply)
        if self.purpose == 'interview_preparation' and context['mode'] == 'suggest':
            from app.plugins.knowledge_interview import interview_setup
            return interview_setup.checked_suggestions(connection, context, reply, config, model, job_id, execution_id, messages)
        return self.assessment.check(connection, self.purpose, context, reply, config, model, job_id,
                                     execution_id, messages, self.candidate_pairs)

    def __call__(self, connection, context, text):
        purpose = self.purpose
        if purpose == 'interview_reference':
            validate_pair({**parse_model_json(text), 'question': context['question']})
            return new_id('reference')
        if purpose == 'interview_review':
            validate_review_preview(parse_model_json(text))
            return new_id('preview')
        if purpose == 'interview_preparation':
            validate_preparation(context, parse_model_json(text))
            return new_id('preparation')
        now = datetime.now(UTC)
        current = interview_context(connection, context['session_id'], purpose)
        unchanged = (current['conversation_revision'] == context['conversation_revision'] if 'conversation_revision' in context
                     else current['turns'] == context['turns'])
        if not unchanged:
            raise ModelJobError('对话已更新，本次结果未追加；请刷新后重新生成')
        if purpose == 'interview_followup':
            value = validate_pair(parse_model_json(text))
            return add_turn(connection, context['session_id'], 'assistant', value['question'], now)
        if purpose != 'interview_feedback':
            raise ModelJobError('未注册的面试处理器')
        if context.get('feedback_format'):
            text = render_feedback(context, parse_model_json(text))
        turn_id = new_id('turn')
        connection.execute("INSERT INTO interview_turn VALUES (?,?,'assistant',?,?)",
                           (turn_id, context['session_id'], text, now.isoformat()))
        mark_model_reflections_stale(connection, local_date(now))
        return turn_id

    def result_view(self, connection, row, result):
        if self.purpose == 'interview_feedback':
            session_id = json.loads(row['input_json'])['session_id']
            with transaction(connection):
                connection.execute('INSERT OR IGNORE INTO question_exposure SELECT t.question_id,? FROM task t '
                                   'JOIN interview_session s ON s.task_id=t.id WHERE s.id=?',
                                   (datetime.now(UTC).isoformat(), session_id))
        if self.purpose in {'interview_followup', 'interview_feedback'}:
            visible = connection.execute('SELECT content FROM interview_turn WHERE id=?', (row['result_id'],)).fetchone()[0]
            return {**result, 'response_text': visible}
        return result


def build_plugin(context):
    context.capability('learning.public')
    context.capability('core.model')
    templates = context.capability('core.templates')
    assessment = context.capability('assessment.public')
    root = Path(__file__).parent
    return PluginSpec(capabilities={'knowledge_interview.start': KnowledgeInterviewAPI()},
                      routers=(router, model_router, configure_pages(templates)),
                      templates=root / 'templates', static=root / 'static',
                      model_tasks={purpose: InterviewModel(purpose, assessment)
                                   for purpose in context.manifest.model_purposes})
