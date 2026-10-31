import json
import sqlite3
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from app.core.llm_config import agnes_configured, configured_modules, get_module_settings_view
from app.core.model_budget import OUTPUT_TOKEN_MAX, OUTPUT_TOKEN_MIN
from app.core.pages import page_context
from app.learning.daily_context import daily_contexts
from app.learning.dashboard import (
    day_details,
)
from app.learning.source_context import source_contexts
from app.storage.dependencies import get_database, get_readonly_database

router = APIRouter()
Database = Annotated[sqlite3.Connection, Depends(get_database)]
ReadDatabase = Annotated[sqlite3.Connection, Depends(get_readonly_database)]


def configure_pages(templates: Jinja2Templates) -> APIRouter:
    @router.get("/settings", response_class=HTMLResponse)
    def settings_page(request: Request, database: ReadDatabase):
        from app.core.module_settings import module_state
        modules = [get_module_settings_view(database, module) for module in configured_modules(database)]
        return templates.TemplateResponse(request=request, name="settings.html",
                                          context=page_context(request, modules=modules, module_state=module_state(database), credential_configured=agnes_configured(), token_min=OUTPUT_TOKEN_MIN, token_max=OUTPUT_TOKEN_MAX))


    @router.get("/days/{day}", response_class=HTMLResponse)
    def day_page(day: date, request: Request, database: Database, scope: Literal['all', 'daily', 'free_practice', 'review', 'interview'] = 'all'):
        return templates.TemplateResponse(request=request, name="day.html", context=page_context(request, **day_details(database, day, scope)))

    @router.get('/practice/archive', response_class=HTMLResponse)
    def practice_archive(request: Request, database: ReadDatabase, page: int = Query(1, ge=1)):
        database.execute('BEGIN')
        total = database.execute("SELECT COUNT(*) FROM task WHERE origin IN ('daily','free_practice') "
                                 "AND status='cancelled'").fetchone()[0]
        tasks = database.execute(
            'SELECT t.id,t.status,t.cancelled_at,t.origin,p.plan_date,q.question_type,v.prompt, '
            'EXISTS(SELECT 1 FROM attempt a WHERE a.task_id=t.id AND a.submitted_at IS NOT NULL) '
            "OR EXISTS(SELECT 1 FROM interview_turn it JOIN interview_session s ON s.id=it.session_id "
            "WHERE s.task_id=t.id AND it.role='user') has_submission "
            'FROM task t JOIN daily_plan p ON p.id=t.plan_id JOIN question q ON q.id=t.question_id '
            'JOIN question_version v ON v.id=t.question_version_id '
            "WHERE t.origin IN ('daily','free_practice') AND t.status='cancelled' "
            'ORDER BY COALESCE(t.cancelled_at,t.created_at) DESC,t.id LIMIT 40 OFFSET ?',
            ((page - 1) * 40,),
        ).fetchall()
        return templates.TemplateResponse(request=request, name='practice_archive.html',
            context=page_context(request, tasks=tasks, total=total, page=page), headers={'Cache-Control':'no-store'})

    @router.get("/practice/{task_id}", response_class=HTMLResponse)
    def practice_page(task_id: str, request: Request, database: Database):
        from app.learning.reference_state import verification
        task = database.execute(
            "SELECT t.*,p.plan_date, q.question_type,q.is_classic, q.current_version_id, v.prompt, v.reference_text, "
            "v.material_status, v.category_path,v.review_basis_id "
            "FROM task t JOIN daily_plan p ON p.id=t.plan_id JOIN question q ON q.id=t.question_id "
            "JOIN question_version v ON v.id=t.question_version_id WHERE t.id=?",
            (task_id,),
        ).fetchone()
        if task is None:
            raise HTTPException(status_code=404, detail="task not found")
        resource = database.execute("SELECT materials_json FROM version_resources WHERE version_id=?",
                                    (task["question_version_id"],)).fetchone()
        materials = json.loads(resource[0]) if resource else []
        latest = database.execute("SELECT * FROM attempt WHERE task_id=? ORDER BY rowid DESC LIMIT 1",
                                  (task_id,)).fetchone()
        interview_session = database.execute(
            "SELECT id FROM interview_session WHERE task_id=? ORDER BY rowid DESC LIMIT 1", (task_id,),
        ).fetchone() if latest and latest['entry_mode'] == 'interview' else None
        job = database.execute("SELECT j.* FROM model_job j JOIN evaluation_job_target target ON target.job_id=j.id "
                               "JOIN attempt a ON a.id=target.attempt_id WHERE a.task_id=? "
                               "ORDER BY a.rowid DESC,j.rowid DESC LIMIT 1", (task_id,)).fetchone()
        active_review_round = database.execute(
            "SELECT id,review_basis_id FROM review_round WHERE question_id=? AND status='active'",
            (task['question_id'],)).fetchone()
        from app.learning.review_schedule import schedule_states
        review_schedule = (schedule_states(database, round_ids=[active_review_round['id']]).get(active_review_round['id'])
                           if active_review_round else None)
        return templates.TemplateResponse(
            request=request,
            name="practice.html",
            context=page_context(request, source_context=source_contexts(database,[task["question_version_id"]])[task["question_version_id"]], task=task, materials=materials, latest=latest, job=job,
                interview_session=interview_session,
                daily_context=daily_contexts(database, [task]).get(task_id),
                review_basis_conflict=bool(active_review_round and
                    active_review_round['review_basis_id'] != task['review_basis_id']),
                active_review_round=active_review_round,
                review_schedule=review_schedule,
                mastery=database.execute('SELECT id,level FROM mastery_assessment WHERE question_id=? '
                    'AND review_basis_id=? ORDER BY rowid DESC LIMIT 1',
                    (task['question_id'], task['review_basis_id'])).fetchone(),
                explicit_unable=bool(latest and latest['answer_text'] is None and latest['code_self_result'] is None and database.execute(
                    'SELECT 1 FROM mastery_assessment WHERE attempt_id=?', (latest['id'],)).fetchone()),
                has_correction=bool(database.execute('SELECT 1 FROM reference_correction WHERE version_id=?', (task['question_version_id'],)).fetchone()),
                reference_verification=verification(database, task['question_version_id']),
                next_task=database.execute("SELECT t.id,(SELECT s.id FROM interview_session s WHERE s.task_id=t.id AND s.status='active' "
                    "AND NOT EXISTS(SELECT 1 FROM attempt a WHERE a.task_id=t.id AND a.submitted_at IS NULL) ORDER BY s.rowid DESC LIMIT 1) session_id "
                    "FROM task t WHERE t.plan_id=? AND t.origin=? AND t.id!=? AND t.status IN ('pending','in_progress') ORDER BY t.created_at LIMIT 1",
                    (task['plan_id'], task['origin'], task_id)).fetchone(),
                interview_derivation=database.execute('SELECT * FROM interview_derivation WHERE question_id=?', (task['question_id'],)).fetchone(),
                adopted=database.execute('SELECT id,verdict FROM evaluation WHERE attempt_id=? AND adopted=1', (latest['id'],)).fetchone() if latest else None,
                counted=bool(database.execute('SELECT 1 FROM valid_review_pass WHERE attempt_id=?', (latest['id'],)).fetchone()) if latest else False,
                derivation=database.execute('SELECT v.prompt FROM question_derivation d JOIN question_version v ON v.id=d.base_version_id WHERE d.question_id=?', (task['question_id'],)).fetchone()),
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
