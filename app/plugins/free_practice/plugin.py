"""One free-practice workflow, including its explicitly registered model tasks."""
from dataclasses import dataclass
from pathlib import Path

from app.core.model_json import parse_model_json
from app.core.plugin_api import PluginSpec
from app.core.plugin_runtime import require_plugin
from app.plugins.free_practice.api import router
from app.plugins.free_practice.batch_api import router as batch_router
from app.plugins.free_practice.free_batches import practice_state
from app.plugins.free_practice.pages import configure_pages
from app.plugins.free_practice.practice_generation import validate_variants
from app.plugins.free_practice.practice_selection import validate_selection
from app.storage.ids import new_id


@dataclass(frozen=True)
class FreePracticeAPI:
    read_state = staticmethod(practice_state)


class Generation:
    def __init__(self, assessment):
        self.assessment = assessment

    def ensure_available(self, connection):
        require_plugin(connection, 'assessment')

    def check_reply(self, connection, context, reply, config, model, job_id, execution_id, messages):
        return self.assessment.check(connection, 'practice_generation', context, reply, config, model,
                                     job_id, execution_id, messages, self.candidate_pairs)

    def __call__(self, connection, context, text):
        validate_variants(context, parse_model_json(text))
        return new_id('generation')

    @staticmethod
    def candidate_pairs(context, value):
        originals = {item['id']: item for item in context['questions']}
        return [{'id': item['base_question_id'], 'question': item['prompt'], 'reference_text': item['reference_text'],
                 'question_type': context['question_type'], 'scope': context['spec']['theme'],
                 'source_context': {key: originals[item['base_question_id']].get(key)
                                    for key in ('prompt', 'category_path', 'version_id', 'reference_correction')}}
                for item in validate_variants(context, value)]


class Selection:
    def __call__(self, connection, context, text):
        validate_selection(context, parse_model_json(text))
        return new_id('selection')


def build_plugin(context):
    context.capability('learning.public')
    context.capability('core.model')
    templates = context.capability('core.templates')
    root = Path(__file__).parent
    return PluginSpec(capabilities={'free_practice.public': FreePracticeAPI()},
                      routers=(router, batch_router, configure_pages(templates)),
                      templates=root / 'templates', static=root / 'static',
                      model_tasks={'practice_generation': Generation(context.capability('assessment.public')),
                                   'practice_selection': Selection()})
