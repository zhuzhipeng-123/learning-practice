import sqlite3
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import HTMLResponse

from app.core.pages import page_context
from app.learning.career_links import link_metadata
from app.plugins.career_interview.sessions import list_sessions, status
from app.storage.dependencies import get_readonly_database


def configure_pages(templates,career):
    router=APIRouter()
    @router.get('/career/interviews',response_class=HTMLResponse)
    def home(request: Request,database: Annotated[sqlite3.Connection,Depends(get_readonly_database)],
             resume_version_id: str | None=Query(None,max_length=200),page: int=Query(1,ge=1),claim_page: int=Query(1,ge=1)):
        database.execute('BEGIN')
        return templates.TemplateResponse(request,'career_interview/home.html',page_context(request,
            catalog=career.interview_catalog(database,resume_version_id,page=claim_page),history=list_sessions(database,page=page)),
            headers={'Cache-Control':'no-store'})

    @router.get('/career/interviews/{session_id}',response_class=HTMLResponse)
    def interview(request: Request,session_id: str,database: Annotated[sqlite3.Connection,Depends(get_readonly_database)],knowledge_page:int=Query(1,ge=1)):
        database.execute('BEGIN')
        return templates.TemplateResponse(request,'career_interview/session.html',page_context(request,interview=status(database,session_id),
            knowledge_links=link_metadata(database,session_id=session_id,page=knowledge_page)),headers={'Cache-Control':'no-store'})
    return router
