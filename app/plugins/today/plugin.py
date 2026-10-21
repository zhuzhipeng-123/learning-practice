"""Explicit daily planning entrypoints; shared task facts stay resident."""
from dataclasses import dataclass
from pathlib import Path

from app.core.plugin_api import PluginSpec
from app.plugins.today.api import router
from app.plugins.today.current_practice import current_daily_batch
from app.plugins.today.pages import configure_pages


@dataclass(frozen=True)
class TodayAPI:
    read_batch = staticmethod(current_daily_batch)


def build_plugin(context):
    context.capability('learning.public')
    templates = context.capability('core.templates')
    root = Path(__file__).parent
    return PluginSpec(capabilities={'today.public': TodayAPI()}, routers=(router, configure_pages(templates, context.capability('reflection.public'))),
                      templates=root / 'templates', static=root / 'static')
