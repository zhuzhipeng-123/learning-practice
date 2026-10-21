import sqlite3
from typing import Annotated
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse

from app.core.pages import page_context
from app.plugins.career_wiki.links import read_links
from app.storage.dependencies import get_readonly_database


def configure_pages(templates,links):
    router=APIRouter()

    @router.get('/career/knowledge-links',response_class=HTMLResponse)
    def page(request:Request,database:Annotated[sqlite3.Connection,Depends(get_readonly_database)],
             claim_id:str|None=Query(None,max_length=200),session_id:str|None=Query(None,max_length=200),
             feedback_id:str|None=Query(None,max_length=200),observation_index:int|None=Query(None,ge=0,le=5),
             page:int=Query(1,ge=1),archived:bool=False):
        database.execute('BEGIN')
        source=None;metadata=None
        try:
            if claim_id is not None:
                if any(value is not None for value in (session_id,feedback_id,observation_index)):raise ValueError('一次选择一个关联来源。')
                source={'claim_id':claim_id}
            elif any(value is not None for value in (session_id,feedback_id,observation_index)):
                source={'session_id':session_id,'feedback_id':feedback_id,'observation_index':observation_index}
            if source:metadata=links.source(database,source,allow_archived=True)
            listing=read_links(database,page=page,archived=archived,source_key=metadata['source_key'] if metadata else None)
            for row in listing['items']:
                row['source_url']=('/career/materials?'+urlencode({'resume_version_id':row['source_resume_version_id'],'claim_id':row['claim_id']})
                    if row['claim_id'] else '/career/interviews/'+row['source_session_id'])
                row['target_url']='/wiki?'+urlencode({'topic_id':row['topic_id']}) if row['topic_id'] else '/questions/'+row['question_id']+'/history'
                row['question']=links.wiki.question_metadata(database,row['question_id']) if row['question_id'] else None
            common={**(source or {}),'archived':str(archived).lower()}
            def page_url(number,history=archived):return '/career/knowledge-links?'+urlencode({**common,'page':number,'archived':str(history).lower()})
            return templates.TemplateResponse(request=request,name='career_wiki/links.html',context=page_context(request,
                source=source,source_metadata=metadata,listing=listing,page_url=page_url),headers={'Cache-Control':'no-store'})
        except ValueError as error:raise HTTPException(422,str(error)) from error
    return router
