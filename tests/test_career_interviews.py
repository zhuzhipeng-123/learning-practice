"""Synthetic project interviews, frozen inputs and append-only learning-independent answers."""
import json
import sqlite3
from contextlib import closing
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.core.exports import export_learning_data, verify_export
from app.core.idempotency import IdempotencyConflictError
from app.core.llm_config import get_module_config, save_module_config
from app.core.model_jobs import ModelJobError
from app.core.plugin_runtime import runtime_for
from app.main import app
from app.plugins.career.dossier import archive_claim, save_claim
from app.plugins.career.profiles import (
    confirm_experiences,
    profile_metadata,
    read_confirmed_context,
    save_experience,
)
from app.plugins.career_interview import sessions
from app.plugins.career_interview.errors import CareerInterviewConflict, CareerInterviewError
from app.plugins.career_interview.model import validate_question
from app.storage.database import connect_database
from app.storage.ownership_schema import CAREER_INTERVIEW_TABLES, TABLES_V18
from scripts.restore_backup import restore_backup

HEADERS={'X-Requested-With':'learning-practice','Idempotency-Key':'career-interview-http'}


@pytest.fixture
def prepared(database):
    for i in range(2):
        save_experience(database,{'kind':'project' if i==0 else 'internship','section_label':'','title':'Synthetic experience '+str(i),
            'organization':'Synthetic org','role':'Builder','period':'2026','content':'I built a bounded workflow. I measured two failure cases. '+str(i),'sort_order':i},'card-'+str(i))
    meta=profile_metadata(database)
    saved=confirm_experiences(database,meta['profile']['revision'],meta['experience_hash'],'resume')
    value=read_confirmed_context(database,saved['version_id'])
    selection={'resume_version_id':value['id'],'experience_ids':[value['experiences'][0]['id']],'claim_ids':[],'evidence_ids':[],'jd_version_id':None}
    career=runtime_for(database).capabilities['career.public']
    return career,selection,value


def prepare(database,prepared,key='start'):
    career,selection,_=prepared
    preview=sessions.preview(database,career,selection,'Implementation')
    started=sessions.start(database,career,selection,'Implementation',preview['fingerprint'],key)
    return started,preview


def question(context,**extra):
    return {'question':'How did you verify the workflow recovery?','focus':'evaluation','claim_ids':[context['materials']['claims'][0]['id']],
            'evidence_ids':[],'checkpoints':[{'text':'Describe the failure cases.','basis':'to_confirm','source_refs':[]}],**extra}


class Model:
    def __init__(self,hook=None,invalid=False):self.calls=[];self.hook=hook;self.invalid=invalid
    def complete(self,messages,**kwargs):
        context=json.loads(messages[1]['content']);self.calls.append((messages,kwargs))
        if self.hook:self.hook(context)
        if self.invalid:content='invalid'
        else:content=json.dumps(question(context))
        return SimpleNamespace(content=content,model='synthetic-career')


def active(database,prepared):
    saved,preview=prepare(database,prepared)
    model=Model();result=sessions.run_opening(database,saved['session_id'],model)
    return saved,preview,result,model


def fact_rows(database):
    return {name:[tuple(row) for row in database.execute('SELECT * FROM "'+name+'" ORDER BY rowid')]
            for name in TABLES_V18-{'schema_version','idempotency_record','model_job','model_job_execution','model_request','llm_module_settings'}}


def test_direct_confirmed_experience_preview_is_query_only_and_excludes_unselected_text(database,prepared):
    career,selection,version=prepared;before=list(database.iterdump())
    value=sessions.preview(database,career,selection)
    assert list(database.iterdump())==before
    claim=value['context']['materials']['claims'][0]
    assert claim['source_type']=='experience' and claim['claim_text']==version['experiences'][0]['content']
    assert version['experiences'][1]['content'] not in json.dumps(value)
    assert database.execute('SELECT count(*) FROM career_claim').fetchone()[0]==0
    assert value['input_characters']<=value['input_limit']


def test_start_freezes_context_and_config_and_replays_before_later_changes(database,prepared):
    saved,preview=prepare(database,prepared)
    assert saved['status']=='preparing' and saved['revision']==0
    request=dict(database.execute('SELECT * FROM model_request WHERE job_id=?',(saved['job_id'],)).fetchone())
    config=get_module_config(database,'career_opening')
    save_module_config(database,'career_opening',config['model'],'A later prompt',config['max_tokens'])
    assert dict(database.execute('SELECT * FROM model_request WHERE job_id=?',(saved['job_id'],)).fetchone())==request
    sessions.end(database,saved['session_id'],0,'end')
    assert sessions.start(database,prepared[0],prepared[1],'Implementation',preview['fingerprint'],'start')==saved
    with pytest.raises(IdempotencyConflictError):sessions.start(database,prepared[0],prepared[1],'Changed',preview['fingerprint'],'start')
    assert database.execute('SELECT count(*) FROM career_interview_session').fetchone()[0]==1
    assert database.execute('SELECT owner_plugin_id FROM model_job').fetchone()[0]=='career_interview'


def test_stale_mutable_claim_preview_is_rejected_without_partial_writes(database,prepared):
    career,selection,version=prepared;item=version['experiences'][0]
    claim=save_claim(database,version['id'],{'origin':'confirmed_text','title':'Claim','claim_text':item['content'],
        'source_span':{**item['content_span'],'quote':item['content']},'contribution':'','metric_definition':'','evidence_state':'needs_evidence','missing_items':''},'claim')['claim']
    selection={**selection,'experience_ids':[],'claim_ids':[claim['id']]}
    preview=sessions.preview(database,career,selection)
    archive_claim(database,claim['id'],1,True,'archive');before=list(database.iterdump())
    with pytest.raises(RuntimeError):sessions.start(database,career,selection,'',preview['fingerprint'],'stale')
    assert list(database.iterdump())==before


@pytest.mark.parametrize('mode',['none','duplicate','other_version','too_many','direction','bad_fingerprint'])
def test_bad_selection_and_preview_have_zero_side_effects(database,prepared,mode):
    career,selection,_=prepared;selection={**selection};direction='';fingerprint='0'*64
    if mode=='none':selection['experience_ids']=[]
    if mode=='duplicate':selection['experience_ids']*=2
    if mode=='other_version':selection['experience_ids']=['missing']
    if mode=='too_many':selection['experience_ids']=['one','two','three','four']
    if mode=='direction':direction='x'*1001
    before=list(database.iterdump())
    with pytest.raises((ValueError,RuntimeError)):sessions.start(database,career,selection,direction,fingerprint,'bad')
    assert list(database.iterdump())==before


def test_opening_is_shared_registered_execution_and_hides_checkpoints(database,prepared):
    before=fact_rows(database);saved,_,result,model=active(database,prepared)
    assert len(model.calls)==1 and result['question']
    assert 'response_text' not in result and 'checkpoints' not in result
    view=sessions.status(database,saved['session_id'])
    assert view['status']=='active' and view['revision']==1
    assert 'checkpoints' not in json.dumps(view) and 'Describe the failure cases' not in json.dumps(view)
    assert sessions.run_opening(database,saved['session_id'],model)==result
    assert len(model.calls)==1 and fact_rows(database)==before


def test_invalid_opening_one_repair_then_original_job_retry_no_extra_session(database,prepared):
    saved,_=prepare(database,prepared);bad=Model(invalid=True)
    with pytest.raises(ModelJobError):sessions.run_opening(database,saved['session_id'],bad)
    assert len(bad.calls)==2 and sessions.status(database,saved['session_id'])['status']=='preparing'
    assert database.execute('SELECT count(*) FROM career_interview_turn').fetchone()[0]==0
    model=Model();sessions.run_opening(database,saved['session_id'],model)
    assert len(model.calls)==1
    assert database.execute('SELECT count(*) FROM model_job').fetchone()[0]==1
    assert database.execute('SELECT count(*) FROM career_interview_session').fetchone()[0]==1


def test_ended_session_cannot_dispatch_or_adopt_late_opening(database,prepared):
    saved,_=prepare(database,prepared)
    model=Model(hook=lambda _:sessions.end(database,saved['session_id'],0,'end-during-call'))
    with pytest.raises(ModelJobError):sessions.run_opening(database,saved['session_id'],model)
    assert database.execute('SELECT count(*) FROM career_interview_turn').fetchone()[0]==0
    with pytest.raises(CareerInterviewConflict):sessions.run_opening(database,saved['session_id'],model)
    assert len(model.calls)==1 and sessions.status(database,saved['session_id'])['status']=='ended'


def test_answer_saved_independently_replay_keeps_exact_original_and_facts(database,prepared):
    saved,_,result,_=active(database,prepared);before=fact_rows(database)
    row=sessions.answer(database,saved['session_id'],1,result['turn_id'],'  My exact answer.  ','answer')
    assert row['saved'] and row['revision']==2
    assert database.execute("SELECT content FROM career_interview_turn WHERE role='user'").fetchone()[0]=='  My exact answer.  '
    assert sessions.answer(database,saved['session_id'],1,result['turn_id'],'  My exact answer.  ','answer')==row
    with pytest.raises(IdempotencyConflictError):sessions.answer(database,saved['session_id'],1,result['turn_id'],'Changed','answer')
    assert fact_rows(database)==before and database.execute('SELECT count(*) FROM model_job').fetchone()[0]==1
    sessions.end(database,saved['session_id'],2,'end')
    assert sessions.answer(database,saved['session_id'],1,result['turn_id'],'  My exact answer.  ','answer')==row


def test_two_connections_one_current_question_accepts_only_one_answer(database,prepared):
    saved,_,result,_=active(database,prepared)
    with closing(connect_database(database.execute('PRAGMA database_list').fetchone()[2])) as second:
        sessions.answer(database,saved['session_id'],1,result['turn_id'],'First exact answer','tab-one')
        with pytest.raises(CareerInterviewConflict):sessions.answer(second,saved['session_id'],1,result['turn_id'],'Other draft','tab-two')
    assert database.execute("SELECT count(*) FROM career_interview_turn WHERE role='user'").fetchone()[0]==1


@pytest.mark.parametrize('mode',['blank','too_long','wrong_turn','wrong_revision','ended'])
def test_rejected_answer_never_changes_saved_turns(database,prepared,mode):
    saved,_,result,_=active(database,prepared);text='Answer';reply=result['turn_id'];revision=1
    if mode=='blank':text='  '
    if mode=='too_long':text='a'*20001
    if mode=='wrong_turn':reply='other'
    if mode=='wrong_revision':revision=0
    if mode=='ended':sessions.end(database,saved['session_id'],1,'end');revision=2
    before=list(database.iterdump())
    with pytest.raises((CareerInterviewConflict,CareerInterviewError)):sessions.answer(database,saved['session_id'],revision,reply,text,'bad-answer')
    assert list(database.iterdump())==before


def test_explicit_saved_evidence_replays_frozen_revision_and_no_implicit_answer_read(database,prepared):
    saved,_,result,_=active(database,prepared);identifier=saved['session_id']
    hidden='PRIVATE SYNTHETIC USER ANSWER'
    sessions.answer(database,identifier,1,result['turn_id'],hidden,'answer')
    before=list(database.iterdump());assert hidden not in json.dumps(sessions.status(database,identifier));assert list(database.iterdump())==before
    dialogue=sessions.reveal(database,identifier,2,'dialogue','reveal')
    assert dialogue['turns'][1]['content']==hidden
    checks=sessions.reveal(database,identifier,2,'checkpoints','checks')
    assert checks['questions'][0]['question']['checkpoints']
    materials=sessions.reveal(database,identifier,2,'materials','materials')
    assert materials['context']['materials']['claims']
    sessions.end(database,identifier,2,'end')
    assert sessions.reveal(database,identifier,2,'dialogue','reveal')==dialogue
    with pytest.raises(CareerInterviewConflict):sessions.reveal(database,identifier,2,'dialogue','new-read')


@pytest.mark.parametrize('mode',['unknown_claim','unknown_evidence','bad_focus','fake_quote','missing_quote','extra','bad_types'])
def test_model_contract_rejects_invented_ids_quotes_or_shapes(database,prepared,mode):
    _,preview=prepare(database,prepared);context={'materials':preview['context']['materials']};value=question(context)
    if mode=='unknown_claim':value['claim_ids']=['invented']
    if mode=='unknown_evidence':value['evidence_ids']=['invented']
    if mode=='bad_focus':value['focus']='random'
    if mode=='fake_quote':value['checkpoints']=[{'text':'A fact','basis':'provided_material','source_refs':[{'kind':'claim','id':value['claim_ids'][0],'quote':'Never in source'}]}]
    if mode=='missing_quote':value['checkpoints'][0]['basis']='provided_material'
    if mode=='extra':value['standard_answer']='Invented personal achievement'
    if mode=='bad_types':value['claim_ids']=[{}]
    with pytest.raises(ModelJobError):validate_question(context,value)


def test_continuous_provided_quote_is_valid_and_frozen(database,prepared):
    _,preview=prepare(database,prepared);context={'materials':preview['context']['materials']};value=question(context)
    value['checkpoints']=[{'text':'Verify the stated implementation','basis':'provided_material',
        'source_refs':[{'kind':'claim','id':value['claim_ids'][0],'quote':'I built a bounded workflow.'}]}]
    assert validate_question(context,value)==value


def test_stable_rows_cannot_be_replaced_updated_deleted_or_cross_replied(database,prepared):
    saved,_,result,_=active(database,prepared)
    for sql,params in [
        ('UPDATE career_interview_turn SET content=? WHERE id=?',('Overwritten',result['turn_id'])),
        ('DELETE FROM career_interview_turn WHERE id=?',(result['turn_id'],)),
        ('INSERT OR REPLACE INTO career_interview_turn SELECT * FROM career_interview_turn WHERE id=?',(result['turn_id'],)),
        ('UPDATE career_interview_session SET context_json=?,revision=revision+1 WHERE id=?',('{}',saved['session_id'])),
        ('DELETE FROM career_interview_session WHERE id=?',(saved['session_id'],)),
        ('INSERT OR REPLACE INTO career_interview_session SELECT * FROM career_interview_session WHERE id=?',(saved['session_id'],)),
    ]:
        with pytest.raises(sqlite3.IntegrityError):database.execute(sql,params)
        database.rollback()
    sessions.answer(database,saved['session_id'],1,result['turn_id'],'Retained','answer')
    assert database.execute('PRAGMA integrity_check').fetchone()[0]=='ok'


def test_private_interview_tables_backup_restores_even_disabled(database,prepared,tmp_path):
    saved,_,result,_=active(database,prepared)
    sessions.answer(database,saved['session_id'],1,result['turn_id'],'Retained answer','answer')
    database.execute("UPDATE plugin_registry SET desired_enabled=0 WHERE plugin_id='career_interview'");database.commit()
    before={table:[tuple(row) for row in database.execute('SELECT * FROM '+table+' ORDER BY rowid')] for table in CAREER_INTERVIEW_TABLES}
    archive=export_learning_data(database,tmp_path/'export.zip',tmp_path/'media')
    assert verify_export(archive,tmp_path/'verification')['question_count']==0
    restore_backup(archive,tmp_path/'restored')
    with closing(connect_database(tmp_path/'restored'/'learning.db')) as connection:
        for table,rows in before.items():assert [tuple(row) for row in connection.execute('SELECT * FROM '+table+' ORDER BY rowid')]==rows


def test_http_gets_do_not_dispatch_or_leak_and_module_failure_names_nested_owner(tmp_path,monkeypatch):
    with TestClient(app) as client:
        with closing(connect_database(tmp_path/'app-data'/'learning.db')) as database:
            save_experience(database,{'kind':'project','section_label':'','title':'Synthetic HTTP','organization':'','role':'','period':'','content':'I implemented a bounded workflow.','sort_order':0},'http-card')
            meta=profile_metadata(database);version=confirm_experiences(database,meta['profile']['revision'],meta['experience_hash'],'http-version')['version_id']
            experience=read_confirmed_context(database,version)['experiences'][0]['id']
        payload={'selection':{'resume_version_id':version,'experience_ids':[experience]},'direction':'Recovery'}
        preview=client.post('/api/career/interviews/preview',headers=HEADERS,json=payload)
        assert preview.status_code==200
        started=client.post('/api/career/interviews/start',headers=HEADERS,json={**payload,'fingerprint':preview.json()['fingerprint']})
        assert started.status_code==200
        identifier=started.json()['session_id']
        with closing(connect_database(tmp_path/'app-data'/'learning.db')) as database:invalid_before=list(database.iterdump())
        for invalid in (chr(0)+'Text',chr(0xD800)+'Text'):
            response=client.post('/api/career/interviews/'+identifier+'/answers',headers={**HEADERS,'Content-Type':'application/json'},content=json.dumps({'expected_revision':0,'reply_to_turn_id':'unknown','content':invalid}).encode('ascii'))
            assert response.status_code==422 and response.json()['request_state']=='failed',response.text
            response=client.post('/api/career/interviews/preview',headers={**HEADERS,'Content-Type':'application/json'},content=json.dumps({**payload,'direction':invalid}).encode('ascii'))
            assert response.status_code==422 and response.json()['request_state']=='failed',response.text
        with closing(connect_database(tmp_path/'app-data'/'learning.db')) as database:
            assert list(database.iterdump())==invalid_before
            model=Model();sessions.run_opening(database,identifier,model)
            turn=sessions.status(database,identifier)['current_question']['id']
            sessions.answer(database,identifier,1,turn,'SECRET USER BODY','http-answer')
            before=list(database.iterdump())
        for url in ['/career/interviews','/career/interviews/'+identifier,'/api/career/interviews/'+identifier+'/status','/api/career/interviews/preparation']:
            response=client.get(url);assert response.status_code==200
            assert 'SECRET USER BODY' not in response.text and 'Describe the failure cases' not in response.text
        with closing(connect_database(tmp_path/'app-data'/'learning.db')) as database:
            assert list(database.iterdump())==before
            database.execute("UPDATE plugin_registry SET desired_enabled=0 WHERE plugin_id='career_interview'");database.commit()
    with TestClient(app) as client:
        response=client.get('/api/career/interviews/'+identifier+'/status')
        assert response.status_code==404 and response.json()['module_id']=='career_interview'
        assert '项目面试' in client.get('/career/interviews').text
        assert client.get('/career').status_code==200


def test_opening_cannot_borrow_a_rebound_runtime(database,prepared,monkeypatch):
    from app.core.plugin_runtime import (
        PluginUnavailable,
        bind_runtime,
        execute_model,
        release_runtime,
    )
    saved,_=prepare(database,prepared)
    registry=runtime_for(database);model=Model()
    def rebind(connection,*args,**kwargs):
        release_runtime(connection);bind_runtime(connection,registry)
        return execute_model(connection,*args,**kwargs)
    monkeypatch.setattr(sessions,'execute_model',rebind)
    with pytest.raises(PluginUnavailable):sessions.run_opening(database,saved['session_id'],model)
    assert not model.calls
    assert database.execute('SELECT count(*) FROM model_job_execution').fetchone()[0]==0
    assert sessions.status(database,saved['session_id'])['status']=='preparing'


def test_aggregate_budget_rejection_occurs_before_any_job(database,prepared):
    career,selection,version=prepared
    # The actual public selector is exercised; large frozen text is still bounded before job creation.
    ids=[]
    for i in range(3):
        row=save_claim(database,version['id'],{'origin':'manual_addendum','title':'Large '+str(i),'claim_text':'a'*20000,
            'source_span':None,'contribution':'b'*4000,'metric_definition':'c'*4000,'evidence_state':'needs_evidence','missing_items':'d'*4000},'large-'+str(i))['claim']
        ids.append(row['id'])
    from app.plugins.career.dossier import save_evidence
    evidence=[]
    for i in range(3):
        row=save_evidence(database,ids[0],i+1,{'kind':'test','title':'Material '+str(i),'excerpt':'z'*12000,
            'locator':'','url':'','commit_hash':'','limitations':'g'*4000},'large-e-'+str(i))['evidence']
        evidence.append(row['id'])
    before=list(database.iterdump())
    from app.core.model_budget import ModelInputError
    with pytest.raises(ModelInputError):
        sessions.start(database,career,{**selection,'experience_ids':[],'claim_ids':ids,'evidence_ids':evidence},'','0'*64,'too-large')
    assert list(database.iterdump())==before and database.execute('SELECT count(*) FROM model_job').fetchone()[0]==0


def test_preparing_session_cannot_be_replaced_through_unique_opening_job(database,prepared):
    saved,_=prepare(database,prepared)
    before=list(database.iterdump())
    with pytest.raises(sqlite3.IntegrityError):
        database.execute("INSERT OR REPLACE INTO career_interview_session SELECT 'replacement',resume_version_id,jd_version_id,context_json,context_hash,status,revision,opening_job_id,created_at,ended_at FROM career_interview_session WHERE id=?",(saved['session_id'],))
    database.rollback()
    assert list(database.iterdump())==before


def test_migration_26_retains_nonempty_career_versions_claims_and_user_configuration(tmp_path,monkeypatch):
    from pathlib import Path

    from fastapi.templating import Jinja2Templates

    from app.core.plugin_manifest import discover_manifests
    from app.core.plugin_registry import build_registry
    from app.core.plugin_runtime import bind_runtime, release_runtime
    from app.storage.database import initialize_database
    from app.storage.migrations import migrate
    connection=connect_database(tmp_path/'old.db')
    try:
        with monkeypatch.context() as historical:
            historical.setattr('app.storage.migrations.CURRENT_VERSION',26)
            initialize_database(connection)
        root=Path(__file__).resolve().parents[1]
        registry=build_registry([item for item in discover_manifests(root/'app/plugins') if item.id=='career'],{'core.templates':Jinja2Templates(directory=root/'app/templates')},{'career':True})
        bind_runtime(connection,registry)
        try:
            card=save_experience(connection,{'kind':'internship','section_label':'','title':'Old synthetic internship','organization':'','role':'','period':'','content':'Old exact manual content','sort_order':0},'old-card')['experience']
            metadata=profile_metadata(connection)
            version=confirm_experiences(connection,metadata['profile']['revision'],metadata['experience_hash'],'old-resume')['version_id']
            save_claim(connection,version,{'origin':'manual_addendum','title':'Old claim','claim_text':card['content'],'source_span':None,'contribution':'','metric_definition':'','evidence_state':'needs_evidence','missing_items':''},'old-claim')
        finally:release_runtime(connection)
        connection.execute("INSERT INTO llm_module_settings VALUES('theory_evaluation','agnes','old-model','Old user prompt',1024,'2026-10-19')")
        connection.execute("UPDATE plugin_registry SET desired_enabled=0 WHERE plugin_id='career'");connection.commit()
        tables=[row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
        before={table:[tuple(row) for row in connection.execute('SELECT * FROM '+table+' ORDER BY rowid')] for table in tables if table not in {'schema_version','plugin_registry'}}
        migrate(connection)
        for table,rows in before.items():assert [tuple(row) for row in connection.execute('SELECT * FROM '+table+' ORDER BY rowid')]==rows
        from app.storage.migrations import CURRENT_VERSION
        assert connection.execute('SELECT max(version) FROM schema_version').fetchone()[0]==CURRENT_VERSION
        assert connection.execute("SELECT desired_enabled FROM plugin_registry WHERE plugin_id='career'").fetchone()[0]==0
        owner=json.loads(connection.execute("SELECT manifest_snapshot_json FROM plugin_registry WHERE plugin_id='career_interview'").fetchone()[0])
        assert set(owner['owns_tables'])==CAREER_INTERVIEW_TABLES and set(owner['model_purposes'])=={'career_opening','career_followup','career_feedback'}
        assert len(list(tmp_path.glob('pre-migration-v26-*.db')))==1
    finally:connection.close()


def test_valid_bounded_question_with_json_escapes_fits_the_saved_contract(database,prepared):
    saved,_=prepare(database,prepared)
    def complete(messages,**kwargs):
        context=json.loads(messages[1]['content'])
        payload=question(context,checkpoints=[{'text':chr(1)*600,'basis':'to_confirm','source_refs':[]} for _ in range(6)])
        from app.plugins.career_interview.sessions import encoded
        assert 20000<len(encoded(payload))<120000
        return SimpleNamespace(content=json.dumps(payload),model='synthetic-escaped-output')
    result=sessions.run_opening(database,saved['session_id'],SimpleNamespace(complete=complete))
    assert result['question']=='How did you verify the workflow recovery?'
    assert sessions.status(database,saved['session_id'])['status']=='active'
    assert database.execute('SELECT length(question_json) FROM career_interview_turn').fetchone()[0]>20000


@pytest.mark.parametrize('value',[chr(0)+'Question',chr(0xD800)+'Question'])
def test_model_non_storable_unicode_is_rejected_before_adoption_and_repaired(database,prepared,value):
    saved,_=prepare(database,prepared);calls=[]
    def complete(messages,**kwargs):
        context=json.loads(messages[1]['content']);calls.append(messages)
        return SimpleNamespace(content=json.dumps(question(context,question=value if len(calls)==1 else 'A repaired project question?')),model='synthetic-repair')
    result=sessions.run_opening(database,saved['session_id'],SimpleNamespace(complete=complete))
    assert result['question']=='A repaired project question?' and len(calls)==2
    assert database.execute('SELECT count(*) FROM career_interview_turn').fetchone()[0]==1


@pytest.mark.parametrize('value',[chr(0)+'Text',chr(0xD800)+'Text'])
def test_non_storable_user_answer_and_preparation_fail_clearly_without_writes(database,prepared,value):
    saved,_,result,_=active(database,prepared);before=list(database.iterdump())
    with pytest.raises(CareerInterviewError):sessions.answer(database,saved['session_id'],1,result['turn_id'],value,'invalid-user')
    assert list(database.iterdump())==before
    with pytest.raises(CareerInterviewError):sessions.preview(database,prepared[0],prepared[1],value)
    assert list(database.iterdump())==before
    with pytest.raises(CareerInterviewError):sessions.preview(database,prepared[0],{**prepared[1],'experience_ids':[value]})
    assert list(database.iterdump())==before
