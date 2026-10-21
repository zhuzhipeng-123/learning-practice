"""Wiki-owned explicit commands and genuinely read-only preview retrieval."""
import sqlite3
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field

from app.plugins.wiki.evidence import wiki_evidence
from app.plugins.wiki.relations import relation_view
from app.plugins.wiki.services.classification import (
    adopt_classification,
    classification_page,
    preview_classification,
)
from app.plugins.wiki.services.documents import reveal_note, topic_metadata
from app.plugins.wiki.services.topics import (
    create_topic,
    link_question,
    save_revision,
    set_relation,
    update_topic,
)
from app.plugins.wiki.targets import find_questions as search_questions
from app.storage.dependencies import get_readonly_database, get_write_database

router = APIRouter(prefix='/api/wiki')
WriteDatabase = Annotated[sqlite3.Connection,Depends(get_write_database)]
ReadDatabase = Annotated[sqlite3.Connection,Depends(get_readonly_database)]
RequestKey = Annotated[str,Header(alias='Idempotency-Key',min_length=1,max_length=200)]


class PreviewRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')


class AdoptionRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    preview_key: str = Field(min_length=1,max_length=200)
    fingerprint: str = Field(pattern=r'^[a-f0-9]{64}$')


class RevealRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    expected_topic_version: int = Field(ge=1)
    expected_revision_id: str = Field(min_length=1,max_length=200)


class RevisionRequest(RevealRequest):
    body_text: str = Field(max_length=100000)
    citations: list[dict] = Field(max_length=100)


class TopicRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    title: str = Field(min_length=1,max_length=200)
    parent_id: str|None = None
    sort_order: int = Field(default=0,ge=-1000000,le=1000000)


class TopicUpdate(TopicRequest):
    expected_version: int = Field(ge=1)
    archived: bool = False


class LinkRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    question_id: str
    expected_version: int = Field(ge=1)
    active: bool = True


class RelationRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    to_topic_id: str = Field(min_length=1,max_length=200)
    kind: Literal['related','prerequisite']
    expected_from_version: int = Field(ge=1)
    expected_to_version: int = Field(ge=1)
    active: bool = True


@router.get('/topics/{topic_id}/graph')
def read_relations(topic_id:str,database:ReadDatabase,response:Response,
                   page:Annotated[int,Query(ge=1)]=1,backlink_page:Annotated[int,Query(ge=1)]=1):
    response.headers['Cache-Control']='no-store'
    try:
        return relation_view(database,topic_id,page=page,backlink_page=backlink_page)
    except ValueError as error:
        raise HTTPException(404,str(error)) from error


@router.post('/topics/{topic_id}/relations')
def edit_relation(topic_id:str,body:RelationRequest,database:WriteDatabase,request_key:RequestKey):
    try:
        return set_relation(database,topic_id,body.to_topic_id,body.kind,body.expected_from_version,
                             body.expected_to_version,request_key,active=body.active)
    except ValueError as error:
        raise HTTPException(422,str(error)) from error


@router.get('/questions')
def find_questions(database:ReadDatabase,response:Response,term:Annotated[str,Query(max_length=200)]='',
                   page:Annotated[int,Query(ge=1)]=1):
    response.headers['Cache-Control']='no-store'
    return search_questions(database,term,page)


@router.get('/topics/{topic_id}')
def read_topic(topic_id:str,database:ReadDatabase,response:Response):
    response.headers['Cache-Control']='no-store'
    try:
        return topic_metadata(database,topic_id)
    except ValueError as error:
        raise HTTPException(404,str(error)) from error


@router.post('/topics')
def new_topic(body:TopicRequest,database:WriteDatabase,request_key:RequestKey):
    try:
        return create_topic(database,body.title,request_key,parent_id=body.parent_id,sort_order=body.sort_order)
    except ValueError as error:
        raise HTTPException(422,str(error)) from error


@router.post('/topics/{topic_id}/metadata')
def edit_topic(topic_id:str,body:TopicUpdate,database:WriteDatabase,request_key:RequestKey):
    try:
        return update_topic(database,topic_id,body.title,body.parent_id,body.sort_order,body.archived,
                            body.expected_version,request_key)
    except ValueError as error:
        raise HTTPException(422,str(error)) from error


@router.post('/topics/{topic_id}/links')
def edit_link(topic_id:str,body:LinkRequest,database:WriteDatabase,request_key:RequestKey):
    try:
        return link_question(database,topic_id,body.question_id,body.expected_version,request_key,active=body.active)
    except ValueError as error:
        raise HTTPException(422,str(error)) from error


@router.post('/topics/{topic_id}/reveal')
def reveal(topic_id:str,body:RevealRequest,database:WriteDatabase,request_key:RequestKey,response:Response):
    response.headers['Cache-Control']='no-store'
    try:
        return reveal_note(database,topic_id,body.expected_topic_version,body.expected_revision_id,request_key)
    except ValueError as error:
        raise HTTPException(404,str(error)) from error


@router.post('/topics/{topic_id}/revision')
def revise(topic_id:str,body:RevisionRequest,database:WriteDatabase,request_key:RequestKey):
    try:
        return save_revision(database,topic_id,body.body_text,body.citations,body.expected_topic_version,
                             body.expected_revision_id,request_key)
    except ValueError as error:
        raise HTTPException(422,str(error)) from error


@router.get('/evidence')
def read_wiki_evidence(database:ReadDatabase,response:Response,topic_id:str|None=None,
                       group:Literal['all','unseen','reinforce','positive','pending']='all',
                       term:Annotated[str,Query(max_length=200)]='',page:Annotated[int,Query(ge=1)]=1):
    response.headers['Cache-Control']='no-store'
    try:
        return wiki_evidence(database,topic_id,group=group,term=term,page=page)
    except ValueError as error:
        raise HTTPException(404,str(error)) from error


@router.post('/classification/preview')
def create_classification_preview(database:WriteDatabase,request_key:RequestKey,body:PreviewRequest|None=None):
    try:
        preview = preview_classification(database,request_key)
        return classification_page(database,preview['preview_key'])
    except ValueError as error:
        raise HTTPException(422,str(error)) from error


@router.get('/classification/preview')
def read_classification_preview(database:ReadDatabase,response:Response,
                                 request_key:Annotated[str,Query(min_length=1,max_length=200)],
                                 page:Annotated[int,Query(ge=1)]=1):
    response.headers['Cache-Control']='no-store'
    try:
        return classification_page(database,request_key,page)
    except ValueError as error:
        raise HTTPException(404,str(error)) from error


@router.post('/classification/adopt')
def accept_classification(body:AdoptionRequest,database:WriteDatabase,request_key:RequestKey):
    try:
        return adopt_classification(database,body.preview_key,body.fingerprint,request_key)
    except ValueError as error:
        raise HTTPException(422,str(error)) from error
