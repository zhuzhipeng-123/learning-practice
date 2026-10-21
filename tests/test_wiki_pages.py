"""Actual Wiki reads, frozen reveals and existing practice entrypoints."""
import sqlite3
from contextlib import closing
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from app.core.idempotency import IdempotencyConflictError
from app.learning.learning_clock import local_today
from app.learning.review_tasks import start_review_task
from app.main import app
from app.plugins.wiki.services.documents import reveal_note, start_question, topic_metadata
from app.plugins.wiki.services.topics import create_topic, get_topic, link_question, save_revision
from app.storage.database import connect_database
from tests.test_entry_plugins import disable
from tests.test_source_context import publish
from tests.test_wiki_evidence import new_version, review
from tests.test_wiki_topics import change


def headers(key):
    return {'X-Requested-With':'learning-practice','Idempotency-Key':key}


def setup(db):
    from tests.test_theory_scope import publish_tree
    publish_tree(db,'wiki-source')
    rows=[dict(row) for row in db.execute('SELECT id,current_version_id FROM question ORDER BY id')]
    root=create_topic(db,'Root','root')
    child=create_topic(db,'Child','child',parent_id=root['id'])
    other=create_topic(db,'Other','other')
    link_question(db,root['id'],rows[0]['id'],root['version'],'root-link')
    link_question(db,child['id'],rows[1]['id'],child['version'],'child-link')
    link_question(db,other['id'],rows[0]['id'],other['version'],'other-link')
    root=get_topic(db,root['id'])
    root=save_revision(db,root['id'],'PRIVATE WIKI NOTE',[{'kind':'question_version','target':rows[1]['current_version_id'],'label':'Frozen question'}],root['version'],root['current_revision_id'],'note')
    db.execute('DELETE FROM question_exposure');db.commit()
    return root,child,other,rows


def test_reveal_records_only_direct_and_revision_citation_union(database):
    root,_child,_other,rows=setup(database)
    # The child would not be exposed without an explicit frozen citation.
    first=reveal_note(database,root['id'],root['version'],root['current_revision_id'],'read')
    assert first['body_text']=='PRIVATE WIKI NOTE'
    assert first['exposed_question_count']==2
    assert {row[0] for row in database.execute('SELECT question_id FROM question_exposure')}=={row['id'] for row in rows}
    before=list(database.iterdump())
    assert reveal_note(database,root['id'],root['version'],root['current_revision_id'],'read')==first
    assert list(database.iterdump())==before
    saved=save_revision(database,root['id'],'NEW BODY',[],root['version'],root['current_revision_id'],'new-note')
    assert saved['current_revision_id']!=root['current_revision_id']
    assert reveal_note(database,root['id'],root['version'],root['current_revision_id'],'read')==first
    with pytest.raises(IdempotencyConflictError):
        reveal_note(database,root['id'],saved['version'],saved['current_revision_id'],'read')


def test_reveal_does_not_propagate_to_subtrees_or_related_topics(database):
    root,child,other,rows=setup(database)
    root=save_revision(database,root['id'],'No cited answer',[],root['version'],root['current_revision_id'],'no-citations')
    database.execute('DELETE FROM question_exposure');database.commit()
    reveal_note(database,root['id'],root['version'],root['current_revision_id'],'direct-only')
    assert [row[0] for row in database.execute('SELECT question_id FROM question_exposure')]==[rows[0]['id']]
    from app.plugins.wiki.evidence import wiki_evidence
    assert wiki_evidence(database,other['id'])['items'][0]['exposure']['recent']
    assert not wiki_evidence(database,child['id'])['items'][0]['exposure']['recent']


def test_stale_reveal_links_or_revision_conflict_has_zero_writes(database):
    root,*_=setup(database)
    changed=change(database,root,'rename',title='Changed')
    before=list(database.iterdump())
    with pytest.raises(IdempotencyConflictError):
        reveal_note(database,root['id'],root['version'],root['current_revision_id'],'stale')
    assert list(database.iterdump())==before
    with pytest.raises(IdempotencyConflictError):
        reveal_note(database,root['id'],changed['version'],'wrong-revision','wrong')
    assert list(database.iterdump())==before


def test_reveal_event_failure_rolls_back_exposure_and_receipt(database):
    root,*_=setup(database)
    database.execute("CREATE TEMP TRIGGER reveal_failure BEFORE INSERT ON wiki_topic_event WHEN NEW.action='reveal' BEGIN SELECT RAISE(ABORT,'synthetic failure'); END")
    before=list(database.iterdump())
    with pytest.raises(sqlite3.IntegrityError,match='synthetic failure'):
        reveal_note(database,root['id'],root['version'],root['current_revision_id'],'broken')
    assert list(database.iterdump())==before


def test_default_html_and_all_gets_never_include_note_or_answers(monkeypatch):
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources',list)
    with TestClient(app) as client,closing(connect_database(app.state.database_path)) as db:
        root,*_=setup(db)
        before=list(db.iterdump())
        for path in ['/wiki','/wiki?topic_id='+root['id'],'/api/wiki/topics/'+root['id'],
                     '/api/wiki/evidence?topic_id='+root['id'],'/api/wiki/questions?term=问题']:
            response=client.get(path)
            assert response.status_code==200,response.text
            assert response.headers['cache-control']=='no-store'
            assert 'PRIVATE WIKI NOTE' not in response.text and '回答 A' not in response.text and '回答 B' not in response.text
        assert list(db.iterdump())==before
        payload={'expected_topic_version':root['version'],'expected_revision_id':root['current_revision_id']}
        response=client.post(f"/api/wiki/topics/{root['id']}/reveal",headers=headers('api-read'),json=payload)
        assert response.status_code==200 and response.json()['body_text']=='PRIVATE WIKI NOTE'
        before=list(db.iterdump())
        assert client.post(f"/api/wiki/topics/{root['id']}/reveal",headers=headers('api-read'),json=payload).json()==response.json()
        assert list(db.iterdump())==before


def test_metadata_and_reveal_revalidate_saved_external_links(database):
    root,*_=setup(database)
    database.execute("UPDATE source SET wiki_url='https://example.feishu.cn/docx/Document'")
    root=save_revision(database,root['id'],'Body',[{'kind':'source','target':'wiki-source','label':'Source'}],root['version'],root['current_revision_id'],'source-note')
    assert topic_metadata(database,root['id'])['citations'][0]['href']
    database.execute("UPDATE source SET wiki_url='https://user:secret@example.feishu.cn/docx/Document'")
    assert topic_metadata(database,root['id'])['citations'][0]['href'] is None


def test_new_theory_review_and_start_share_transaction_and_receipt(database):
    q=publish(database)
    result=start_question(database,q['id'],q['current_version_id'],None,None,'start',start_review_task,None)
    assert result['url'].startswith('/practice/')
    assert database.execute('SELECT count(*) FROM review_round').fetchone()[0]==1
    assert database.execute('SELECT count(*) FROM attempt').fetchone()[0]==0
    before=list(database.iterdump())
    new_version(database,q['id'])
    assert start_question(database,q['id'],q['current_version_id'],None,None,'start',start_review_task,None)==result
    assert len(list(database.iterdump()))>=len(before)
    assert database.execute('SELECT count(*) FROM task').fetchone()[0]==1


def test_failed_start_rolls_back_new_membership(database):
    q=publish(database)
    def fail(*_):
        raise RuntimeError('failed task publication')
    before=list(database.iterdump())
    with pytest.raises(RuntimeError):
        start_question(database,q['id'],q['current_version_id'],None,None,'fail',fail,None)
    assert list(database.iterdump())==before


@pytest.mark.parametrize('choice',[None,'keep_existing','use_current'])
def test_existing_old_basis_requires_explicit_choice(database,choice):
    q=publish(database)
    old_round=review(database,q['id'])
    current=new_version(database,q['id'])
    database.commit()
    if choice is None:
        before=list(database.iterdump())
        with pytest.raises(IdempotencyConflictError):
            start_question(database,q['id'],current,None,old_round,'start',start_review_task,None)
        assert list(database.iterdump())==before
    else:
        result=start_question(database,q['id'],current,choice,old_round,'start',start_review_task,None)
        task=db_task=database.execute('SELECT t.*,v.review_basis_id FROM task t JOIN question_version v ON v.id=t.question_version_id WHERE t.id=?',(result['url'].split('/')[-1],)).fetchone()
        active=database.execute("SELECT * FROM review_round WHERE status='active'").fetchone()
        assert task['review_basis_id']==active['review_basis_id']
        assert (active['id']==old_round)==(choice=='keep_existing')
        assert db_task['origin']=='review'


def test_missing_optional_review_does_not_create_membership(database):
    q=publish(database)
    before=list(database.iterdump())
    with pytest.raises(ValueError,match='复习模块未启用'):
        start_question(database,q['id'],q['current_version_id'],None,None,'missing',None,None)
    assert list(database.iterdump())==before


def test_keep_old_complete_basis_is_not_blocked_by_incomplete_new_version(database):
    q=publish(database)
    old_round=review(database,q['id'])
    current=new_version(database,q['id'])
    database.execute("UPDATE question_version SET material_status='media_required' WHERE id=?",(current,))
    database.commit()
    result=start_question(database,q['id'],current,'keep_existing',old_round,'keep-old',start_review_task,None)
    task=database.execute('SELECT question_version_id FROM task WHERE id=?',(result['url'].split('/')[-1],)).fetchone()
    assert task['question_version_id']==q['current_version_id']
    assert database.execute('SELECT status FROM review_round WHERE id=?',(old_round,)).fetchone()[0]=='active'


def test_code_without_round_starts_existing_explicit_interview_without_mastery(database):
    from app.plugins.knowledge_interview.plugin import KnowledgeInterviewAPI
    q=publish(database,'code')
    result=start_question(database,q['id'],q['current_version_id'],None,None,'code',start_review_task,KnowledgeInterviewAPI())
    assert result['url'].startswith('/interview/')
    assert database.execute('SELECT count(*) FROM review_round').fetchone()[0]==0
    assert database.execute('SELECT count(*) FROM mastery_assessment').fetchone()[0]==0


def test_same_day_pending_draft_reuses_existing_practice(database):
    from app.learning.practice import start_attempt
    from app.learning.task_allocation import add_tasks, ensure_daily_plan
    q=publish(database)
    plan=ensure_daily_plan(database,local_today(),'plan')
    task=add_tasks(database,plan['plan_id'],[q['id']],'daily','task')['created_task_ids'][0]
    start_attempt(database,task,'daily',datetime.now(UTC))
    before=list(database.iterdump())
    assert start_question(database,q['id'],q['current_version_id'],None,None,'reuse',start_review_task,None)['url']=='/practice/'+task
    assert database.execute('SELECT count(*) FROM review_round').fetchone()[0]==0
    assert len(list(database.iterdump()))>len(before) # only the frozen entry receipt


def test_provenance_visible_on_practice_interview_history_and_wiki(monkeypatch):
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources',list)
    with TestClient(app) as client,closing(connect_database(app.state.database_path)) as db:
        q=publish(db)
        root=create_topic(db,'Topic','topic')
        link_question(db,root['id'],q['id'],root['version'],'link')
        start=start_question(db,q['id'],q['current_version_id'],None,None,'practice',start_review_task,None)
        from app.learning.interview import start_session
        session=start_session(db,start['url'].split('/')[-1],datetime.now(UTC));db.commit()
        for url in [start['url'],'/interview/'+session,f"/questions/{q['id']}/history",'/wiki?topic_id='+root['id']]:
            response=client.get(url)
            assert response.status_code==200,response.text
            assert '原文一级' in response.text and '原文二级' in response.text
            assert 'https://example.feishu.cn/docx/Document#question' in response.text
        old=q['current_version_id']
        publish(db,h1='New first',revision='2');db.commit()
        response=client.post(f"/api/questions/{q['id']}/knowledge",headers=headers('view-old'),json={'version_id':old})
        assert response.status_code==200 and response.json()['source_context']['h1']=='原文一级'


def test_wiki_disabled_routes_absent_but_resident_history_context_retained(tmp_path,monkeypatch):
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources',list)
    with TestClient(app) as client,closing(connect_database(app.state.database_path)) as db:
        q=publish(db);create_topic(db,'Kept topic','kept');disable(db,'wiki');disable(db,'sources');db.commit()
    with TestClient(app) as client:
        assert client.get('/wiki').status_code==404
        assert client.get('/api/wiki/evidence').status_code==404
        response=client.get(f"/questions/{q['id']}/history")
        assert response.status_code==200 and '原文一级' in response.text
        assert client.get('/settings').status_code==200


def test_topic_api_invalid_and_stale_updates_are_recoverable(monkeypatch):
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources',list)
    with TestClient(app) as client:
        created=client.post('/api/wiki/topics',headers=headers('create'),json={'title':'<script>Title</script>'})
        assert created.status_code==200,created.text
        value=created.json();path='/api/wiki/topics/'+value['id']
        assert '&lt;script&gt;Title&lt;/script&gt;' in client.get('/wiki?topic_id='+value['id']).text
        data={'title':'Changed','parent_id':None,'expected_version':value['version']}
        assert client.post(path+'/metadata',headers=headers('change'),json=data).status_code==200
        assert client.post(path+'/metadata',headers=headers('stale'),json=data).status_code==409
        assert client.post('/api/wiki/topics',headers=headers('blank'),json={'title':' '}).status_code==422
