from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from app.core.pages import page_context


def configure_pages(templates):
    router = APIRouter()
    @router.get("/interview", response_class=HTMLResponse)
    def interview_page(request: Request):
        return templates.TemplateResponse(
            request=request,
            name="knowledge_interview/interview.html",
            context=page_context(request),
        )

    return router
