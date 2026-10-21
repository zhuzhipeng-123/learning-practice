from dataclasses import dataclass
from pathlib import Path

from fastapi.responses import JSONResponse

from app.core.plugin_api import PluginSpec
from app.plugins.career.api import router
from app.plugins.career.dossier import claim_link_metadata, interview_catalog, read_selected_context
from app.plugins.career.dossier_api import router as dossier_router
from app.plugins.career.errors import CareerConflict, CareerError
from app.plugins.career.pages import configure_pages
from app.plugins.career.profiles import read_confirmed_context


@dataclass(frozen=True)
class CareerAPI:
    claim_link_metadata=staticmethod(claim_link_metadata)
    read_confirmed_context=staticmethod(read_confirmed_context)
    read_selected_context=staticmethod(read_selected_context)
    interview_catalog=staticmethod(interview_catalog)


def invalid(request,error):
    return JSONResponse({'detail':str(error),'request_state':'failed'},status_code=422)


def conflict(request,error):
    return JSONResponse({'detail':str(error),'request_state':'failed'},status_code=409)


def build_plugin(context):
    root=Path(__file__).parent
    return PluginSpec(capabilities={'career.public':CareerAPI()},
                      routers=(router,dossier_router,configure_pages(context.capability('core.templates'))),
                      templates=root/'templates',static=root/'static',
                      exceptions={CareerError:invalid,CareerConflict:conflict})
