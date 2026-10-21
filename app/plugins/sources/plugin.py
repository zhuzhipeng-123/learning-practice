"""The sole source-management registration and startup entrypoint."""

import logging
from dataclasses import dataclass
from pathlib import Path

from app.core.model_json import parse_model_json
from app.core.plugin_api import PluginSpec
from app.plugins.sources.api import router
from app.plugins.sources.bootstrap import register_initial_sources
from app.plugins.sources.pages import configure_pages
from app.plugins.sources.source_coverage import parsing_context, validate_suggestions
from app.plugins.sources.source_refresh import source_status
from app.storage.ids import new_id


@dataclass(frozen=True)
class SourceAPI:
    read_status = staticmethod(source_status)


class SourceParsing:
    prepare = staticmethod(parsing_context)

    def __call__(self, connection, context, text):
        validate_suggestions(context, parse_model_json(text))
        return new_id('analysis')


def startup(context):
    connection, app = context.connection, context.app
    try:
        register_initial_sources(connection)
    except (OSError, UnicodeError, ValueError, KeyError, TypeError) as error:
        logging.getLogger(__name__).warning('Initial source configuration could not be loaded: %s', error)
        app.state.source_bootstrap_warning = ('本地题源配置未能读取。请修正配置文件后在题库页重新读取；'
                                              '已有题目和学习记录仍可使用，也可以在本页登记来源。')


def build_plugin(context):
    context.capability('learning.public')
    context.capability('core.model')
    templates = context.capability('core.templates')
    root = Path(__file__).parent
    return PluginSpec(capabilities={'sources.public': SourceAPI()},
                      routers=(router, configure_pages(templates)), templates=root / 'templates',
                      static=root / 'static', model_tasks={'source_parsing': SourceParsing()}, startup=startup)
