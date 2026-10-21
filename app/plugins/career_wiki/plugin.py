from pathlib import Path

from app.core.plugin_api import PluginSpec
from app.plugins.career_wiki.api import configure_api
from app.plugins.career_wiki.links import Links
from app.plugins.career_wiki.pages import configure_pages


def build_plugin(context):
    links=Links(context.capability('career.public'),context.capability('career_interview.public'),context.capability('wiki.public'))
    root=Path(__file__).parent
    return PluginSpec(capabilities={'career_wiki.public':links},
        routers=(configure_api(links),configure_pages(context.capability('core.templates'),links)),
        templates=root/'templates',static=root/'static')
