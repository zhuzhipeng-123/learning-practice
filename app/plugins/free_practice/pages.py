import sqlite3
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse

from app.core.pages import page_context
from app.learning.dashboard import heatmap
from app.learning.learning_clock import local_today
from app.learning.source_status import saved_source_status as source_status
from app.plugins.free_practice.free_requests import ORIGINAL_LIMIT, VARIANT_LIMIT
from app.storage.dependencies import get_database

Database = Annotated[sqlite3.Connection, Depends(get_database)]


def configure_pages(templates):
    router = APIRouter()
    @router.get("/free-practice", response_class=HTMLResponse)
    def free_page(request: Request, database: Database):
        from app.plugins.free_practice.free_batches import practice_state
        plans = database.execute(
            "SELECT id, plan_date FROM daily_plan ORDER BY plan_date DESC LIMIT 7"
        ).fetchall()
        return templates.TemplateResponse(
            request=request,
            name="free_practice/free_practice.html",
            context=page_context(request, plans=plans, sources=source_status(database), heatmap=heatmap(database, local_today(), 'free_practice'),
                                 original_limit=ORIGINAL_LIMIT, variant_limit=VARIANT_LIMIT, free_state=practice_state(database)),
        )

    return router
