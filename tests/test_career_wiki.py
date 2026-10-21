"""Human adoption, resident protection and independent knowledge practice using synthetic data."""
import json
import sqlite3
from contextlib import closing
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from app.core.exports import export_learning_data, verify_export
from app.core.idempotency import IdempotencyConflictError
from app.core.module_settings import module_state
from app.core.ownership import ownership_snapshots
from app.core.plugin_runtime import bind_runtime, release_runtime, runtime_for
from app.learning.career_links import link_metadata, question_link_metadata
from app.main import app
from app.plugins.career.dossier import archive_claim, save_claim
from app.plugins.career_interview import sessions
from app.plugins.career_interview.continuation import run_request
from app.plugins.career_wiki.links import read_links
from app.plugins.wiki.services.topics import create_topic, get_topic, link_question, save_revision
from app.storage.database import connect_database, initialize_database
from app.storage.migrations import CURRENT_VERSION
from scripts.restore_backup import restore_backup
from tests import test_career_interviews as interviews
from tests.test_career_continuation import Model, answer_first
from tests.test_career_dossier import claim_values
from tests.test_practice_review import seed_question
from tests.test_wiki_pages import headers, setup
from tests.test_wiki_topics import change


def prepare(db):
    prepared=interviews.prepared.__wrapped__(db)
    claim=save_claim(db,prepared[2]['id'],claim_values(prepared[2]),'claim')['claim']
    identifier=answer_first(db,prepared)
    feedback=run_request(db,identifier,'career_feedback',2,None,'feedback',Model('feedback'))
    root,child,other,questions=setup(db)
    code=seed_question(db,'code')
    link_question(db,child['id'],code,get_topic(db,child['id'])['version'],'child-code')
    return {'claim':claim,'session':identifier,'feedback':feedback,'root':root,'child':child,
        'other':other,'questions':questions,'code':code,'links':runtime_for(db).capabilities['career_wiki.public']}


@pytest.fixture
def linked(database):return prepare(database)


def source(value,kind='feedback'):
    return {'claim_id':value['claim']['id']} if kind=='claim' else {
        'session_id':value['session'],'feedback_id':value['feedback']['id'],'observation_index':0}


def adopt(db,value,kind='feedback',target=None,key='adopt'):
    target=target or {'topic_id':value['root']['id']};selection=source(value,kind)
    preview=value['links'].preview(db,selection,target)
    return value['links'].adopt(db,selection,target,preview['fingerprint'],key),preview


def test_preview_has_no_body_no_write_and_adoption_changes_only_owned_edge_receipt(database,linked):
    before=list(database.iterdump());facts=interviews.fact_rows(database)
    preview=linked['links'].preview(database,source(linked),{'topic_id':linked['root']['id']})
    assert list(database.iterdump())==before
    text=json.dumps(preview)
    assert 'I measured' not in text and 'PRIVATE WIKI NOTE' not in text and 'Provide the baseline' not in text
    assert database.execute('SELECT count(*) FROM career_knowledge_link').fetchone()[0]==0
    first,_=adopt(database,linked)
    assert first['link']['source_revision']==2 and first['link']['archived']==0
    assert interviews.fact_rows(database)==facts
    assert ownership_snapshots(database)['career_wiki']['owns_tables']==['career_knowledge_link']
    assert database.execute('SELECT count(*) FROM question_exposure').fetchone()[0]==0


def test_duplicate_confirmation_replay_survives_mutable_changes_and_archive(database,linked):
    first,preview=adopt(database,linked,'claim')
    same,_=adopt(database,linked,'claim',key='second-confirmation')
    assert first==same and database.execute('SELECT count(*) FROM career_knowledge_link').fetchone()[0]==1
    archived=linked['links'].archive(database,first['link']['id'],1,True,'archive')
    archive_claim(database,linked['claim']['id'],1,True,'archive-claim')
    change(database,linked['root'],'rename',title='Changed after adoption')
    before=list(database.iterdump())
    assert linked['links'].adopt(database,source(linked,'claim'),preview['selection']['target'],preview['fingerprint'],'adopt')==first
    assert linked['links'].archive(database,first['link']['id'],1,True,'archive')==archived
    assert list(database.iterdump())==before
    with pytest.raises(IdempotencyConflictError):
        linked['links'].adopt(database,source(linked),preview['selection']['target'],preview['fingerprint'],'adopt')
    assert list(database.iterdump())==before


@pytest.mark.parametrize('changed',['claim','topic','question'])
def test_preview_staleness_rejects_atomically(database,linked,changed):
    kind='claim' if changed=='claim' else 'feedback'
    target={'question_id':linked['code']} if changed=='question' else {'topic_id':linked['root']['id']}
    preview=linked['links'].preview(database,source(linked,kind),target)
    if changed=='claim':
        save_claim(database,linked['claim']['resume_version_id'],claim_values(interviews.read_confirmed_context(database,linked['claim']['resume_version_id']),title='Changed'),
            'edit-claim',claim_id=linked['claim']['id'],expected_revision=1)
    elif changed=='topic':change(database,linked['root'],'edit-topic',title='Changed')
    else:
        # Publication of a new real version, rather than a mocked capability.
        from tests.test_wiki_evidence import new_version
        new_version(database,linked['code']);database.commit()
    before=list(database.iterdump())
    with pytest.raises(IdempotencyConflictError):linked['links'].adopt(database,source(linked,kind),target,preview['fingerprint'],'stale')
    assert list(database.iterdump())==before


@pytest.mark.parametrize('mode',['both_sources','both_targets','bool_index','out_of_range','missing_observation','wrong_session','nul','surrogate'])
def test_invalid_source_or_target_has_zero_writes(database,linked,mode):
    chosen=source(linked);target={'topic_id':linked['root']['id']}
    if mode=='both_sources':chosen['claim_id']=linked['claim']['id']
    elif mode=='both_targets':target['question_id']=linked['code']
    elif mode=='bool_index':chosen['observation_index']=False
    elif mode=='out_of_range':chosen['observation_index']=6
    elif mode=='missing_observation':chosen['observation_index']=1
    elif mode=='wrong_session':chosen['session_id']='not-this-session'
    else:chosen['feedback_id']=chr(0) if mode=='nul' else chr(0xd800)
    before=list(database.iterdump())
    with pytest.raises(ValueError):linked['links'].adopt(database,chosen,target,'0'*64,'bad')
    assert list(database.iterdump())==before


def test_archive_cas_retains_edge_and_restores_explicitly(database,linked):
    first,_=adopt(database,linked);identifier=first['link']['id']
    archived=linked['links'].archive(database,identifier,1,True,'archive')
    assert archived['link']['revision']==2 and read_links(database)['total']==0
    before=list(database.iterdump())
    with pytest.raises(IdempotencyConflictError):linked['links'].archive(database,identifier,1,False,'stale')
    with pytest.raises(IdempotencyConflictError):adopt(database,linked,key='cannot-unarchive-by-adopt')
    assert list(database.iterdump())==before
    restored=linked['links'].archive(database,identifier,2,False,'restore')
    assert restored['link']['id']==identifier and restored['link']['revision']==3


def test_link_identity_is_retained_and_database_replace_is_rejected(database,linked):
    first,_=adopt(database,linked);identifier=first['link']['id'];before=list(database.iterdump())
    for statement,args in [
        ('DELETE FROM career_knowledge_link WHERE id=?',(identifier,)),
        ("UPDATE career_knowledge_link SET source_title='changed',revision=revision+1 WHERE id=?",(identifier,)),
        ('INSERT OR REPLACE INTO career_knowledge_link SELECT * FROM career_knowledge_link WHERE id=?',(identifier,)),
    ]:
        with pytest.raises(sqlite3.IntegrityError):database.execute(statement,args)
        database.rollback();assert list(database.iterdump())==before


def test_feedback_read_freezes_exact_direct_and_citation_union_and_receipt(database,linked):
    direct,_=adopt(database,linked,target={'question_id':linked['questions'][0]['id']},key='direct')
    topic,_=adopt(database,linked,key='topic')
    initial=sessions.reveal(database,linked['session'],2,'feedback','read',feedback_id=linked['feedback']['id'])
    expected=sorted(row['id'] for row in linked['questions'])
    assert initial['exposed_question_ids']==expected and initial['exposed_question_count']==2
    assert linked['code'] not in initial['exposed_question_ids']
    linked['links'].archive(database,topic['link']['id'],1,True,'archive-topic')
    linked['links'].archive(database,direct['link']['id'],1,True,'archive-direct')
    before=list(database.iterdump())
    assert sessions.reveal(database,linked['session'],2,'feedback','read',feedback_id=linked['feedback']['id'])==initial
    assert list(database.iterdump())==before
    later=sessions.reveal(database,linked['session'],2,'feedback','later-read',feedback_id=linked['feedback']['id'])
    assert later['exposed_question_ids']==[] and later['exposed_question_count']==0


def test_link_adopted_after_read_does_not_rewrite_past_read(database,linked):
    first=sessions.reveal(database,linked['session'],2,'feedback','before',feedback_id=linked['feedback']['id'])
    assert first['exposed_question_count']==0
    adopt(database,linked)
    assert sessions.reveal(database,linked['session'],2,'feedback','before',feedback_id=linked['feedback']['id'])==first
    assert database.execute('SELECT count(*) FROM question_exposure').fetchone()[0]==0
    new=sessions.reveal(database,linked['session'],2,'feedback','after',feedback_id=linked['feedback']['id'])
    assert new['exposed_question_count']==2


def test_reveal_receipt_failure_rolls_back_exposure(database,linked):
    adopt(database,linked)
    database.execute("CREATE TEMP TRIGGER fail_receipt BEFORE INSERT ON idempotency_record WHEN NEW.operation='career_interview_reveal' BEGIN SELECT RAISE(ABORT,'synthetic receipt failure'); END")
    before=list(database.iterdump())
    with pytest.raises(sqlite3.IntegrityError,match='synthetic receipt failure'):
        sessions.reveal(database,linked['session'],2,'feedback','broken-read',feedback_id=linked['feedback']['id'])
    assert list(database.iterdump())==before


def test_bridge_disabled_keeps_feedback_protection_and_both_sources_independent(database,linked):
    adopt(database,linked);registry=runtime_for(database)
    release_runtime(database);bind_runtime(database,replace(registry,effective={key:value for key,value in registry.effective.items() if key!='career_wiki'}))
    value=sessions.reveal(database,linked['session'],2,'feedback','off-read',feedback_id=linked['feedback']['id'])
    assert value['exposed_question_count']==2
    assert link_metadata(database,topic_id=linked['root']['id'])['total']==1
    assert runtime_for(database).capabilities['career.public'].claim_link_metadata(database,linked['claim']['id'])['id']==linked['claim']['id']


def test_bounded_backlinks_are_readonly_and_question_cards_use_one_batch(database,linked):
    target={'question_id':linked['code']};adopt(database,linked,'claim',target)
    adopt(database,linked,target=target,key='feedback-edge')
    before=list(database.iterdump());queries=[];database.set_trace_callback(queries.append)
    database.execute('PRAGMA query_only=ON')
    try:
        result=question_link_metadata(database,[row['id'] for row in linked['questions']]+[linked['code']])
        assert result[linked['code']]['total']==2 and len(result[linked['code']]['items'])==2
        assert len([sql for sql in queries if sql.startswith('SELECT')])==1
        assert link_metadata(database,question_id=linked['code'])['total']==2
        assert 'source_span' not in json.dumps(result) and 'I built' not in json.dumps(result)
    finally:database.set_trace_callback(None);database.execute('PRAGMA query_only=OFF')
    assert list(database.iterdump())==before


def test_pagination_retains_oldest_link_without_bridge_code(database,linked):
    for number in range(21):
        topic=create_topic(database,'Link target '+str(number),'new-topic-'+str(number))
        adopt(database,linked,target={'topic_id':topic['id']},key='edge-'+str(number))
    first=link_metadata(database,session_id=linked['session'])
    last=link_metadata(database,session_id=linked['session'],page=2)
    assert first['total']==last['total']==21 and len(first['items'])==20 and len(last['items'])==1
    assert first['items'][0]['id']!=last['items'][0]['id']


def test_full_backup_retains_nonempty_links_and_frozen_exposure_receipts(database,linked,tmp_path):
    adopt(database,linked)
    saved=sessions.reveal(database,linked['session'],2,'feedback','read',feedback_id=linked['feedback']['id'])
    before=[tuple(row) for row in database.execute('SELECT * FROM career_knowledge_link')]
    database.execute("UPDATE plugin_registry SET desired_enabled=0 WHERE plugin_id='career_wiki'");database.commit()
    archive=export_learning_data(database,tmp_path/'links.zip',tmp_path/'media')
    assert verify_export(archive,tmp_path/'verify')['question_count']==3
    restore_backup(archive,tmp_path/'restored')
    with closing(connect_database(tmp_path/'restored/learning.db')) as db:
        assert [tuple(row) for row in db.execute('SELECT * FROM career_knowledge_link')]==before
        assert json.loads(db.execute("SELECT result_json FROM idempotency_record WHERE request_key='read'").fetchone()[0])==saved
        assert db.execute("SELECT desired_enabled FROM plugin_registry WHERE plugin_id='career_wiki'").fetchone()[0]==0


def test_new_topic_revision_changes_only_a_new_feedback_read(database,linked):
    adopt(database,linked)
    first=sessions.reveal(database,linked['session'],2,'feedback','first',feedback_id=linked['feedback']['id'])
    topic=get_topic(database,linked['root']['id'])
    code_version=database.execute('SELECT current_version_id FROM question WHERE id=?',(linked['code'],)).fetchone()[0]
    save_revision(database,topic['id'],'A newly cited explanation',
        [{'kind':'question_version','target':code_version,'label':'New reference'}],topic['version'],topic['current_revision_id'],'new-note')
    database.execute('DELETE FROM question_exposure');database.commit()
    before=list(database.iterdump())
    assert sessions.reveal(database,linked['session'],2,'feedback','first',feedback_id=linked['feedback']['id'])==first
    assert list(database.iterdump())==before
    second=sessions.reveal(database,linked['session'],2,'feedback','second',feedback_id=linked['feedback']['id'])
    assert set(second['exposed_question_ids'])=={linked['code'],linked['questions'][0]['id']}


def test_claim_links_and_other_feedbacks_are_not_exposed_by_unrelated_read(database,linked):
    adopt(database,linked,'claim')
    second=run_request(database,linked['session'],'career_feedback',2,None,'second-feedback',Model('feedback'))
    current=source(linked);target={'question_id':linked['code']}
    preview=linked['links'].preview(database,current,target)
    linked['links'].adopt(database,current,target,preview['fingerprint'],'original-feedback-edge')
    result=sessions.reveal(database,linked['session'],2,'feedback','second-read',feedback_id=second['id'])
    assert result['exposed_question_count']==0
    assert database.execute('SELECT count(*) FROM question_exposure').fetchone()[0]==0


def test_ended_session_feedback_remains_linkable_without_new_model_or_turn(database,linked):
    sessions.end(database,linked['session'],2,'end')
    facts=interviews.fact_rows(database)
    rows=[tuple(row) for row in database.execute('SELECT * FROM career_interview_turn')]
    jobs=database.execute('SELECT count(*) FROM model_job').fetchone()[0]
    first,_=adopt(database,linked)
    assert first['link']['feedback_id']==linked['feedback']['id']
    assert jobs==database.execute('SELECT count(*) FROM model_job').fetchone()[0]
    assert [tuple(row) for row in database.execute('SELECT * FROM career_interview_turn')]==rows
    assert interviews.fact_rows(database)==facts


def test_archived_source_or_target_prevents_new_edges_and_restore(database,linked):
    first,_=adopt(database,linked)
    linked['links'].archive(database,first['link']['id'],1,True,'archive')
    change(database,linked['root'],'archive-topic',archived=True)
    before=list(database.iterdump())
    with pytest.raises(IdempotencyConflictError):adopt(database,linked,key='new')
    with pytest.raises(IdempotencyConflictError):linked['links'].archive(database,first['link']['id'],2,False,'restore')
    assert list(database.iterdump())==before
    archive_claim(database,linked['claim']['id'],1,True,'archive-claim')
    with pytest.raises(IdempotencyConflictError):adopt(database,linked,'claim',target={'question_id':linked['code']},key='claim-edge')


def test_http_explicit_practice_uses_existing_wiki_command_and_replays_after_archive(monkeypatch):
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources',list)
    with TestClient(app) as client,closing(connect_database(app.state.database_path)) as db:
        value=prepare(db);question=value['questions'][0];saved,_=adopt(db,value,target={'question_id':question['id']})
        before=interviews.fact_rows(db)
        assert not db.execute('SELECT 1 FROM task').fetchone()
        body={'expected_revision':1,'expected_version_id':question['current_version_id'],'review_choice':None,'expected_round_id':None}
        path='/api/career/knowledge-links/'+saved['link']['id']+'/practice'
        response=client.post(path,headers=headers('practice'),json=body)
        assert response.status_code==200,response.text
        assert response.json()['url'].startswith('/practice/')
        assert db.execute('SELECT count(*) FROM task').fetchone()[0]==1
        assert db.execute('SELECT count(*) FROM review_round').fetchone()[0]==1
        assert db.execute('SELECT count(*) FROM mastery_assessment').fetchone()[0]==0
        assert db.execute('SELECT count(*) FROM valid_review_pass').fetchone()[0]==0
        for name in ('question','question_version','attempt','evaluation'):
            assert [tuple(row) for row in db.execute('SELECT * FROM '+name+' ORDER BY rowid')]==before[name]
        value['links'].archive(db,saved['link']['id'],1,True,'archive-link')
        replay=client.post(path,headers=headers('practice'),json=body)
        assert replay.json()==response.json()
        assert db.execute('SELECT count(*) FROM task').fetchone()[0]==1
        rejected=client.post(path,headers=headers('practice-again'),json=body)
        assert rejected.status_code==409


def test_http_default_gets_preview_adoption_backlinks_and_missing_dependencies(monkeypatch):
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources',list)
    with TestClient(app) as client,closing(connect_database(app.state.database_path)) as db:
        value=prepare(db);chosen=source(value);target={'topic_id':value['root']['id']}
        before=list(db.iterdump())
        for path in ['/career/knowledge-links','/career/knowledge-links?claim_id='+value['claim']['id'],
            '/api/career/knowledge-links','/api/career/knowledge-links/targets?kind=question',
            '/api/career/knowledge-links/targets?kind=topic&term=Root']:
            response=client.get(path);assert response.status_code==200,response.text
            assert response.headers['cache-control']=='no-store'
            assert 'PRIVATE WIKI NOTE' not in response.text and 'I measured' not in response.text
        preview=client.post('/api/career/knowledge-links/preview',headers=headers('unused'),json={'source':chosen,'target':target})
        assert preview.status_code==200 and list(db.iterdump())==before
        body={'source':chosen,'target':target,'fingerprint':preview.json()['fingerprint']}
        saved=client.post('/api/career/knowledge-links',headers=headers('http-adopt'),json=body)
        assert saved.status_code==200,saved.text
        for path in ['/wiki?topic_id='+value['root']['id'],'/career/interviews/'+value['session']]:
            response=client.get(path);assert response.status_code==200,response.text
            assert saved.json()['link']['source_title'] in response.text and 'I measured' not in response.text and 'PRIVATE WIKI NOTE' not in response.text
        for index in range(20):
            topic=create_topic(db,'Additional history '+str(index),'history-topic-'+str(index))
            adopt(db,value,target={'topic_id':topic['id']},key='history-edge-'+str(index))
        old_page=client.get('/career/interviews/'+value['session']+'?knowledge_page=2')
        assert old_page.status_code==200 and '第2 / 2页' in old_page.text
        assert saved.json()['link']['source_title'] in old_page.text and 'I measured' not in old_page.text
        module=next(item for item in module_state(db)['modules'] if item['id']=='wiki')
        assert any(item['id']=='career_wiki' for item in module['impact']['off'])
        db.execute("UPDATE plugin_registry SET desired_enabled=0 WHERE plugin_id='wiki'");db.commit()
    with TestClient(app) as client:
        response=client.post('/api/career/knowledge-links',headers=headers('http-adopt'),json=body)
        assert response.status_code==404 and response.json()['module_id']=='career_wiki'
        assert client.get('/career/interviews/'+value['session']).status_code==200
        older=client.get('/career/interviews/'+value['session']+'?knowledge_page=2')
        assert older.status_code==200 and saved.json()['link']['source_title'] in older.text
        assert client.get('/career/materials').status_code==200


def test_v28_migration_preserves_nonempty_private_and_learning_records(database,linked):
    database.execute('DROP TABLE career_knowledge_link')
    database.execute("DELETE FROM plugin_registry WHERE plugin_id='career_wiki'")
    database.execute('DELETE FROM schema_version WHERE version>28');database.commit()
    tables=[row[0] for row in database.execute("SELECT name FROM sqlite_master WHERE type='table'") if row[0] not in {'plugin_registry','schema_version'}]
    before={name:[tuple(row) for row in database.execute('SELECT * FROM '+name)] for name in tables}
    assert before['career_claim'] and before['career_interview_feedback'] and before['question']
    initialize_database(database)
    assert database.execute('SELECT max(version) FROM schema_version').fetchone()[0]==CURRENT_VERSION
    assert database.execute('SELECT count(*) FROM career_knowledge_link').fetchone()[0]==0
    for name,rows in before.items():assert [tuple(row) for row in database.execute('SELECT * FROM '+name)]==rows,name
    assert ownership_snapshots(database)['career_wiki']['owns_tables']==['career_knowledge_link']
