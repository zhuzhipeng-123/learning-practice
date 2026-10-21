import json
from pathlib import Path

from fastapi import APIRouter, Request

from app.core.plugin_api import ModelTaskSettings, PluginSpec


class SampleQuestion:
    settings = ModelTaskSettings('Sample question', 'Answer the supplied question.',
                                 'Return JSON with an answer string.', 'Test a registered model purpose.',
                                 1024, 'A short synthetic answer.')

    def prepare(self, connection, target):
        return {'source_id': target, 'question': 'How?'}

    def __call__(self, connection, context, text):
        value = json.loads(text)
        if set(value) != {'answer'} or not isinstance(value['answer'], str) or not value['answer']:
            raise ValueError('invalid sample answer')
        return value['answer']


def build_plugin(context):
    router = APIRouter()
    templates = context.capability('core.templates')

    @router.get('/sample')
    def sample(request: Request):
        return templates.TemplateResponse(request, 'sample/index.html', {'message': 'Local sample plugin'})

    root = Path(__file__).parent
    return PluginSpec(
        capabilities={'sample.public': lambda: 'sample capability'}, routers=(router,),
        templates=root / 'templates', static=root / 'static',
        model_tasks={'sample_question': SampleQuestion()},
    )
