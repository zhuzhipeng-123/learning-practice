import sqlite3
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field

from app.core.idempotency import IdempotencyConflictError, _load_idempotent, _save_idempotent
from app.core.plugin_runtime import require_plugin
from app.plugins.career_wiki.links import read_links
from app.storage.dependencies import get_readonly_database, get_write_database
from app.storage.transactions import transaction

ReadDatabase=Annotated[sqlite3.Connection,Depends(get_readonly_database)]
WriteDatabase=Annotated[sqlite3.Connection,Depends(get_write_database)]
RequestKey=Annotated[str,Header(alias='Idempotency-Key',min_length=1,max_length=200)]


class Selection(BaseModel):
    model_config=ConfigDict(extra='forbid')
    source: dict
    target: dict


class Adoption(Selection):
    fingerprint: str=Field(pattern=r'^[a-f0-9]{64}$')


class Archive(BaseModel):
    model_config=ConfigDict(extra='forbid')
    expected_revision: int=Field(ge=1,strict=True)
    archived: bool=Field(strict=True)


class Practice(BaseModel):
    model_config=ConfigDict(extra='forbid')
    expected_revision: int=Field(ge=1,strict=True)
    expected_version_id: str=Field(min_length=1,max_length=200)
    review_choice: Literal['keep_existing','use_current']|None=None
    expected_round_id: str|None=Field(default=None,max_length=200)


def configure_api(links):
    router=APIRouter(prefix='/api/career/knowledge-links')

    @router.get('')
    def listing(database:ReadDatabase,response:Response,page:int=Query(1,ge=1),archived:bool=False,
                source_key:str|None=Query(None,max_length=410)):
        response.headers['Cache-Control']='no-store';database.execute('BEGIN')
        return read_links(database,page=page,archived=archived,source_key=source_key)

    @router.get('/targets')
    def targets(database:ReadDatabase,response:Response,kind:Literal['topic','question']='topic',
                term:str=Query('',max_length=200),page:int=Query(1,ge=1)):
        response.headers['Cache-Control']='no-store';database.execute('BEGIN')
        if kind=='question':return links.wiki.find_questions(database,term,page)
        values=[row for row in links.wiki.read_topics(database) if term.strip().casefold() in row['title'].casefold()]
        total=len(values);pages=max(1,(total+29)//30);page=min(page,pages)
        return {'items':values[(page-1)*30:page*30],'page':page,'page_count':pages,'total':total}

    @router.post('/preview')
    def preview(body:Selection,database:ReadDatabase,response:Response):
        response.headers['Cache-Control']='no-store'
        try:return links.preview(database,body.source,body.target)
        except ValueError as error:raise HTTPException(422,str(error)) from error

    @router.post('')
    def adopt(body:Adoption,database:WriteDatabase,key:RequestKey):
        try:return links.adopt(database,body.source,body.target,body.fingerprint,key)
        except ValueError as error:raise HTTPException(422,str(error)) from error

    @router.post('/{identifier}/archive')
    def archive(identifier:str,body:Archive,database:WriteDatabase,key:RequestKey):
        try:return links.archive(database,identifier,body.expected_revision,body.archived,key)
        except ValueError as error:raise HTTPException(422,str(error)) from error

    @router.post('/{identifier}/practice')
    def practice(identifier:str,body:Practice,database:WriteDatabase,key:RequestKey):
        payload={'id':identifier,**body.model_dump()}
        with transaction(database):
            saved=_load_idempotent(database,key,'career_link_practice',payload)
            if saved is not None:return saved
            require_plugin(database,'career_wiki')
            row=database.execute('SELECT * FROM career_knowledge_link WHERE id=?',(identifier,)).fetchone()
            if row is None or row['archived'] or row['revision']!=body.expected_revision:
                raise IdempotencyConflictError('关联已变化，请重读列表；原记录保留。')
            if not row['question_id']:raise HTTPException(422,'先关联一道具体题目，再开始知识练习。')
            try:
                result=links.wiki.start_question(database,row['question_id'],body.expected_version_id,
                    body.review_choice,body.expected_round_id,key+':wiki')
            except ValueError as error:raise HTTPException(409,str(error)) from error
            from datetime import UTC, datetime
            _save_idempotent(database,key,'career_link_practice',payload,result,datetime.now(UTC).isoformat())
            return result
    return router
