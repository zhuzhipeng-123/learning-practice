"""Only the Wiki's implemented public services are contributed at this stage."""
from dataclasses import dataclass
from pathlib import Path

from app.core.plugin_api import PluginSpec
from app.plugins.wiki.api import router
from app.plugins.wiki.evidence import wiki_evidence
from app.plugins.wiki.pages import configure_pages
from app.plugins.wiki.services.topics import get_topic, read_topics
from app.plugins.wiki.targets import Practice, find_questions, question_metadata


@dataclass(frozen=True)
class WikiAPI:
    start_question: object
    find_questions = staticmethod(find_questions)
    question_metadata = staticmethod(question_metadata)
    read_topics = staticmethod(read_topics)
    link_target = staticmethod(get_topic)
    read_evidence = staticmethod(wiki_evidence)


def build_plugin(context):
    context.capability('learning.public')
    root = Path(__file__).parent
    pages = configure_pages(context.capability('core.templates'),context.capability('review.start'),
                            context.capability('knowledge_interview.start'))
    return PluginSpec(capabilities={'wiki.public': WikiAPI(Practice(context.capability('review.start'),context.capability('knowledge_interview.start')))}, routers=(router,pages),
                      templates=root/'templates',static=root/'static')
