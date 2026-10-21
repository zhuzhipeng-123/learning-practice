import sqlite3
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import HTMLResponse

from app.core.pages import page_context
from app.learning.career_links import link_metadata
from app.plugins.career.dossier import claim_detail, dossier_state, read_jd
from app.plugins.career.errors import CareerError
from app.plugins.career.profiles import profile_metadata, read_confirmed_context
from app.storage.dependencies import get_readonly_database


def configure_pages(templates):
    router=APIRouter()
    @router.get('/career',response_class=HTMLResponse)
    def career(request: Request,database: Annotated[sqlite3.Connection,Depends(get_readonly_database)],
               page: int=Query(1,ge=1),archive_page: int=Query(1,ge=1)):
        database.execute('BEGIN')
        value=profile_metadata(database,page=page,archive_page=archive_page)
        return templates.TemplateResponse(request=request,name='career/career.html',
                                           context=page_context(request,career=value),headers={'Cache-Control':'no-store'})
    @router.get('/career/materials',response_class=HTMLResponse)
    def materials(request: Request,database: Annotated[sqlite3.Connection,Depends(get_readonly_database)],
                  resume_version_id: str | None=Query(None,max_length=200),claim_id: str | None=Query(None,max_length=200),
                  jd_version_id: str | None=Query(None,max_length=200),page: int=Query(1,ge=1),
                  archive: bool=False,evidence_page: int=Query(1,ge=1),evidence_archive: bool=False,
                  jd_page: int=Query(1,ge=1),resume_page: int=Query(1,ge=1),knowledge_page:int=Query(1,ge=1)):
        database.execute('BEGIN')
        profile=profile_metadata(database,page=resume_page)
        state=dossier_state(database,resume_version_id,page=page,archived=archive,jd_page=jd_page)
        frozen=read_confirmed_context(database,state['resume_version_id']) if state['resume_version_id'] else None
        detail=claim_detail(database,claim_id,page=evidence_page,archived=evidence_archive) if claim_id else None
        if detail and detail['claim']['resume_version_id']!=state['resume_version_id']:
            raise CareerError('主张属于另一确认版本，请从对应版本进入。')
        job=read_jd(database,jd_version_id) if jd_version_id else None
        current_job=read_jd(database,state['current_jd_version_id']) if state['current_jd_version_id'] else None
        return templates.TemplateResponse(request=request,name='career/materials.html',
            context=page_context(request,career=profile,dossier=state,frozen=frozen,detail=detail,jd_draft=job,current_jd=current_job,
                knowledge_links=link_metadata(database,claim_id=claim_id,page=knowledge_page) if claim_id else None),
            headers={'Cache-Control':'no-store'})
    return router
