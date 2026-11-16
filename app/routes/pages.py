from datetime import date
from typing import Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from app.core.llm_config import agnes_configured, configured_modules, get_module_settings_view
from app.core.model_budget import OUTPUT_TOKEN_MAX, OUTPUT_TOKEN_MIN
from app.core.pages import page_context
from app.learning.dashboard import (
    day_details,
)
from app.learning.source_context import source_contexts
from app.routes.dependencies import Database, ReadDatabase
from app.routes.practice_context import practice_page_context

router = APIRouter()


def review_return_path(value: str | None) -> str | None:
    if not value or not value.startswith('/review') or any(ord(char) < 32 or char == '\x7f' for char in value):
        return None
    parts = urlsplit(value)
    if not parts.scheme and not parts.netloc and parts.path == '/review':
        return parts.geturl()
    return None


def configure_pages(templates: Jinja2Templates) -> APIRouter:
    @router.get('/search', response_class=HTMLResponse)
    def search_page(request: Request, database: ReadDatabase, q: str = Query('', max_length=100),
                    scope: Literal['all', 'source', 'record'] = 'all',
                    page: int = Query(1, ge=1, le=1_000_000)):
        from app.learning.search import learning_search
        database.execute('BEGIN')
        return templates.TemplateResponse(request=request, name='search.html',
            context=page_context(request, **learning_search(database, q, scope, page)),
            headers={'Cache-Control': 'no-store', 'Referrer-Policy': 'no-referrer'})

    @router.get("/settings", response_class=HTMLResponse)
    def settings_page(request: Request, database: ReadDatabase):
        from app.core.module_settings import module_state
        modules = [get_module_settings_view(database, module) for module in configured_modules(database)]
        return templates.TemplateResponse(request=request, name="settings.html",
                                          context=page_context(request, modules=modules, module_state=module_state(database), credential_configured=agnes_configured(), token_min=OUTPUT_TOKEN_MIN, token_max=OUTPUT_TOKEN_MAX))


    @router.get("/days/{day}", response_class=HTMLResponse)
    def day_page(day: date, request: Request, database: Database, scope: Literal['all', 'daily', 'free_practice', 'review', 'interview'] = 'all'):
        return templates.TemplateResponse(request=request, name="day.html", context=page_context(request, **day_details(database, day, scope)))

    @router.get('/practice/archive', include_in_schema=False)
    def practice_archive():
        return RedirectResponse('/', status_code=303)

    @router.get("/practice/{task_id}", response_class=HTMLResponse)
    def practice_page(task_id: str, request: Request, database: Database,
                      return_to: str | None = Query(None, max_length=1000),
                      record: str | None = Query(None, min_length=1, max_length=200)):
        context = practice_page_context(database, task_id, record)
        if context is None or (record is not None and context['record'] is None):
            raise HTTPException(status_code=404, detail="task not found")
        return templates.TemplateResponse(
            request=request, name="practice.html", context=page_context(request, review_return=review_return_path(return_to), **context),
        )


    @router.get("/interview/{session_id}", response_class=HTMLResponse)
    def interview_session_page(session_id: str, request: Request, database: Database):
        session = database.execute("SELECT s.*,v.prompt,t.question_id,q.question_type FROM interview_session s JOIN question_version v "
                                   "ON v.id=s.question_version_id JOIN task t ON t.id=s.task_id JOIN question q ON q.id=t.question_id WHERE s.id=?", (session_id,)).fetchone()
        if session is None:
            raise HTTPException(404, "面试会话不存在")
        turns = database.execute("SELECT * FROM interview_turn WHERE session_id=? ORDER BY rowid", (session_id,)).fetchall()
        dialogue = database.execute("SELECT t.* FROM interview_turn t WHERE t.session_id=? AND NOT EXISTS "
            "(SELECT 1 FROM model_job j WHERE j.result_id=t.id AND j.purpose='interview_feedback') "
            "ORDER BY t.rowid", (session_id,)).fetchall()
        latest_question = None
        if dialogue and session["status"] == "active" and database.execute("SELECT 1 FROM model_job WHERE result_id=? "
                                                                       "AND purpose='interview_followup'", (dialogue[-1]["id"],)).fetchone():
            latest_question = dialogue[-1]["content"]
        return templates.TemplateResponse(request=request, name="interview_session.html",
                                          context=page_context(request, source_context=source_contexts(database,[session["question_version_id"]])[session["question_version_id"]], session=session, turns=turns, latest_question=latest_question,
                                                               latest_turn_id=dialogue[-1]['id'] if latest_question else '',
                                                               code_assessment=database.execute('SELECT code_self_result FROM attempt WHERE task_id=? AND submitted_at IS NOT NULL ORDER BY rowid DESC LIMIT 1', (session['task_id'],)).fetchone()))


    @router.get('/questions/{question_id}/history', response_class=HTMLResponse)
    def question_history_page(question_id: str, request: Request, database: ReadDatabase, page: int = Query(1, ge=1)):
        from app.learning.history import question_history
        database.execute('BEGIN')
        history = question_history(database, question_id, page)
        if history is None:
            raise HTTPException(404, '题目不存在')
        return templates.TemplateResponse(request=request, name='question_history.html', context=page_context(request,
            source_context=source_contexts(database,[history['question']['current_version_id']])[history['question']['current_version_id']], **history),headers={'Cache-Control':'no-store'})


    return router
