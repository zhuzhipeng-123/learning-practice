"""Review browsing and start actions; rounds and pass rules remain resident."""
from pathlib import Path

from app.core.plugin_api import PluginSpec
from app.learning.review_tasks import start_review_task
from app.plugins.review.api import router
from app.plugins.review.pages import configure_pages


def build_plugin(context):
    context.capability('learning.public')
    templates = context.capability('core.templates')
    root = Path(__file__).parent
    return PluginSpec(capabilities={'review.start': start_review_task}, routers=(router, configure_pages(templates)),
                      templates=root / 'templates', static=root / 'static')
