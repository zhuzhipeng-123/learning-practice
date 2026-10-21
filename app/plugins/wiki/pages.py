"""Server-rendered navigation and question cards never include note bodies."""
import sqlite3
from typing import Annotated, Literal
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from app.core.pages import page_context
from app.learning.career_links import link_metadata, question_link_metadata
from app.learning.source_context import source_contexts
from app.learning.source_display import source_displays
from app.plugins.wiki.api import RequestKey, WriteDatabase
from app.plugins.wiki.evidence import topic_summaries, wiki_evidence
from app.plugins.wiki.relations import relation_view, topic_tree
from app.plugins.wiki.services.documents import start_question, topic_metadata
from app.plugins.wiki.services.topics import read_topics
from app.storage.dependencies import get_readonly_database

ReadDatabase = Annotated[sqlite3.Connection,Depends(get_readonly_database)]


def configure_pages(templates, review_start, interview_start):
    router = APIRouter()

    @router.get('/wiki')
    def wiki_page(request:Request,database:ReadDatabase,topic_id:str|None=None,
                  group:Literal['all','unseen','reinforce','positive','pending']='all',
                  term:Annotated[str,Query(max_length=200)]='',page:Annotated[int,Query(ge=1)]=1,
                  relation_page:Annotated[int,Query(ge=1)]=1,backlink_page:Annotated[int,Query(ge=1)]=1,
                  knowledge_page:Annotated[int,Query(ge=1)]=1):
        try:
            topics = read_topics(database)
            all_topics = {row['id']:row for row in read_topics(database,include_archived=True)}
            evidence = wiki_evidence(database,topic_id,group=group,term=term,page=page)
            topic = topic_metadata(database,topic_id) if topic_id else None
            summaries = topic_summaries(database,[row['id'] for row in topics])
            _,topics = topic_tree(topics)
            by_id = all_topics
            for row in topics:
                seen,parent,ancestors = {row['id']},row['parent_id'],[]
                row['depth'] = 0
                while parent in by_id and parent not in seen:
                    row['depth'] += 1
                    ancestors.append(parent)
                    seen.add(parent)
                    parent = by_id[parent]['parent_id']
                row['summary'] = summaries[row['id']]
                row['ancestors'] = ' '.join(ancestors)
            breadcrumb = []
            current = topic
            seen = set()
            while current and current['id'] not in seen:
                seen.add(current['id'])
                breadcrumb.insert(0,current)
                current = by_id.get(current['parent_id'])
            contexts = source_contexts(database,[row['current_version_id'] for row in evidence['items']])
            career_links = question_link_metadata(database,[row['question_id'] for row in evidence['items']])
            direct = {row[0] for row in database.execute('SELECT question_id FROM wiki_topic_question WHERE topic_id=? AND active=1',(topic_id,))}
            for row in evidence['items']:
                row['source_context'] = contexts[row['current_version_id']]
                row['direct_link'] = row['question_id'] in direct
                row['career_links'] = career_links[row['question_id']]
            graph = relation_view(database,topic_id,page=relation_page,backlink_page=backlink_page,
                                  summaries=summaries) if topic else None
            common = {**({'topic_id':topic_id} if topic_id else {}),'group':group,'term':term,
                      'page':evidence['page'],'relation_page':graph['page'] if graph else 1,
                      'backlink_page':graph['backlinks']['page'] if graph else 1}
            def page_url(number):
                return '/wiki?'+urlencode({**common,'page':number})+'#wiki-cards'
            def relation_url(key,number):
                return '/wiki?'+urlencode({**common,key:number})+('#wiki-backlinks' if key=='backlink_page' else '#wiki-relationships')
            result = templates.TemplateResponse(request=request,name='wiki/wiki.html',context=page_context(request,
                sources=list(source_displays(database).values()),topics=topics,topic=topic,breadcrumb=breadcrumb,evidence=evidence,
                graph=graph,relation_url=relation_url,
                knowledge_links=link_metadata(database,topic_id=topic_id,page=knowledge_page) if topic_id else None,
                previous_url=page_url(evidence['page']-1) if evidence['page']>1 else None,
                next_url=page_url(evidence['page']+1) if evidence['page']<evidence['page_count'] else None))
            result.headers['Cache-Control']='no-store'
            return result
        except ValueError as error:
            raise HTTPException(404,str(error)) from error

    @router.post('/api/wiki/questions/{question_id}/start')
    def start(question_id:str,body:StartRequest,database:WriteDatabase,request_key:RequestKey,response:Response):
        response.headers['Cache-Control']='no-store'
        try:
            return start_question(database,question_id,body.expected_version_id,body.review_choice,
                                  body.expected_round_id,request_key,review_start,interview_start)
        except ValueError as error:
            raise HTTPException(409,str(error)) from error

    return router


class StartRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    expected_version_id: str = Field(min_length=1,max_length=200)
    review_choice: Literal['keep_existing','use_current']|None = None
    expected_round_id: str|None = None
