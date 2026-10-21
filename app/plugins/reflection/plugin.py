"""Daily reflection works independently of Today."""
import sqlite3
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse

from app.core.model_json import parse_model_json
from app.core.pages import page_context
from app.core.plugin_api import PluginSpec
from app.learning.dashboard import latest_reflections
from app.learning.learning_clock import local_today
from app.learning.reflections import save_model_reflection, view_model_reflection
from app.plugins.reflection.api import router
from app.plugins.reflection.context import reflection_context
from app.plugins.reflection.model_api import router as model_router
from app.plugins.reflection.reflection_quality import checked_reflection, validate_reflection
from app.storage.dependencies import get_readonly_database


class ReflectionAPI:
    template = 'reflection/reflection_panel.html'

    @staticmethod
    def read(connection, day):
        return latest_reflections(connection, day)


class DailyReflection:
    @staticmethod
    def prepare(connection, target):
        return reflection_context(connection, date.fromisoformat(target))

    check_reply = staticmethod(checked_reflection)

    def __call__(self, connection, context, text):
        payload = validate_reflection(context, parse_model_json(text))
        day = date.fromisoformat(context['activity_date'])
        result_id = save_model_reflection(connection, day, payload['content'], payload['covered_ids'], datetime.now(UTC))
        if reflection_context(connection, day) != context:
            connection.execute('UPDATE reflection SET stale=1 WHERE id=?', (result_id,))
        return result_id

    @staticmethod
    def result_view(connection, row, result):
        return {**result, **view_model_reflection(connection, row['result_id'], datetime.now(UTC))}


def build_plugin(context):
    context.capability('learning.public')
    context.capability('core.model')
    templates = context.capability('core.templates')
    pages = APIRouter()

    @pages.get('/reflections', response_class=HTMLResponse)
    def reflection_page(request: Request, database: Annotated[sqlite3.Connection, Depends(get_readonly_database)]):
        today = local_today()
        return templates.TemplateResponse(request=request, name='reflection/reflections.html',
                                          context=page_context(request, today=today, reflection=latest_reflections(database, today)))

    root = Path(__file__).parent
    return PluginSpec(capabilities={'reflection.public': ReflectionAPI()}, routers=(model_router, router, pages),
                      templates=root / 'templates', static=root / 'static',
                      model_tasks={'daily_reflection': DailyReflection()})
