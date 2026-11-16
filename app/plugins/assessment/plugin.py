"""Optional automatic evaluation and generated-pair review."""
from dataclasses import dataclass
from pathlib import Path

from app.core.model_json import parse_model_json
from app.core.plugin_api import PluginSpec
from app.core.plugin_runtime import require_plugin
from app.plugins.assessment import evaluation_jobs, question_quality
from app.plugins.assessment.api import router
from app.plugins.assessment.theory_design_generation import TheoryQuestionDesignTask
from app.plugins.assessment.theory_design_intent import prepare_design
from app.plugins.assessment.theory_design_jobs import schedule_design
from app.plugins.assessment.theory_design_prompts import GENERATION_PURPOSE, REVIEW_PURPOSE
from app.plugins.assessment.theory_design_review import TheoryDesignReviewTask
from app.storage.ids import new_id


@dataclass(frozen=True)
class AssessmentAPI:
    prepare_design = staticmethod(prepare_design)
    schedule_design = staticmethod(schedule_design)

    @staticmethod
    def check(connection, module, context, reply, config, model, job_id, execution_id, messages, pairs_builder):
        require_plugin(connection, 'assessment')
        return question_quality.checked_reply(connection, module, context, reply, config, model,
                                              job_id, execution_id, messages, pairs_builder)


class TheoryEvaluation:
    load_job = staticmethod(evaluation_jobs.load_job)
    run_job = staticmethod(evaluation_jobs._run_job)

    def __call__(self, connection, context, text):
        raise ValueError('理论评价须恢复其已保存作答的 job')


class QuestionQuality:
    def __call__(self, connection, context, text):
        question_quality.validate_quality(context, parse_model_json(text))
        return new_id('quality')

    @staticmethod
    def check_reply(connection, context, reply, config, model, job_id, execution_id, messages):
        if any(item.get('examples') for item in context['items']):
            return question_quality.checked_quality_format(connection, context, reply, config, model,
                                                          job_id, execution_id, messages)
        return reply


def build_plugin(context):
    context.capability('learning.public')
    context.capability('core.model')
    return PluginSpec(capabilities={'assessment.public': AssessmentAPI()}, routers=(router,),
                      static=Path(__file__).parent / 'static',
                      model_tasks={
                          'theory_evaluation': TheoryEvaluation(),
                          'question_quality': QuestionQuality(),
                          GENERATION_PURPOSE: TheoryQuestionDesignTask(),
                          REVIEW_PURPOSE: TheoryDesignReviewTask(),
                      })
