from dataclasses import dataclass
from pathlib import Path

from fastapi.responses import JSONResponse

from app.core.plugin_api import PluginSpec
from app.plugins.career_interview.api import configure_api
from app.plugins.career_interview.continuation import feedback_link_metadata, read_feedback
from app.plugins.career_interview.errors import CareerInterviewConflict, CareerInterviewError
from app.plugins.career_interview.feedback import Feedback
from app.plugins.career_interview.model import Followup, Opening
from app.plugins.career_interview.pages import configure_pages
from app.plugins.career_interview.sessions import status


@dataclass(frozen=True)
class InterviewAPI:
    feedback_link_metadata=staticmethod(feedback_link_metadata)
    read_session=staticmethod(status)
    read_feedback=staticmethod(read_feedback)


def invalid(request,error):
    return JSONResponse({'detail':str(error),'request_state':'failed'},status_code=422)


def conflict(request,error):
    return JSONResponse({'detail':str(error),'request_state':'failed'},status_code=409)


def build_plugin(context):
    root=Path(__file__).parent;career=context.capability('career.public')
    return PluginSpec(capabilities={'career_interview.public':InterviewAPI()},
        routers=(configure_api(career),configure_pages(context.capability('core.templates'),career)),
        templates=root/'templates',static=root/'static',model_tasks={'career_opening':Opening(),'career_followup':Followup(),'career_feedback':Feedback()},
        exceptions={CareerInterviewError:invalid,CareerInterviewConflict:conflict})
