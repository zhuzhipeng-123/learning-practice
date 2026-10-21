"""Synthetic manual claims, retained evidence and optional job descriptions."""
import json
import sqlite3
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from app.core.exports import export_learning_data, verify_export
from app.core.idempotency import IdempotencyConflictError
from app.main import app
from app.plugins.career.dossier import (
    archive_claim,
    archive_evidence,
    claim_detail,
    dossier_state,
    read_jd,
    read_selected_context,
    save_claim,
    save_evidence,
    save_focus,
    save_jd,
    select_jd,
)
from app.plugins.career.errors import CareerConflict, CareerError
from app.plugins.career.profiles import (
    confirm_experiences,
    profile_metadata,
    read_confirmed_context,
    save_experience,
)
from app.storage.database import connect_database, initialize_database
from app.storage.migrations import CURRENT_VERSION, migrate
from app.storage.ownership_schema import CAREER_DOSSIER_TABLES, CAREER_PROFILE_TABLES
from scripts.restore_backup import restore_backup

HEADERS={'X-Requested-With':'learning-practice','Idempotency-Key':'dossier-http'}


@pytest.fixture
def context(database):
    save_experience(database,{'kind':'project','section_label':'','title':'Synthetic project','organization':'','role':'','period':'','content':'I built a bounded workflow. I measured the failure cases.','sort_order':0},'card')
    metadata=profile_metadata(database)
    result=confirm_experiences(database,metadata['profile']['revision'],metadata['experience_hash'],'resume')
    return read_confirmed_context(database,result['version_id'])


def claim_values(context,**extra):
    item=context['experiences'][0]
    return {'origin':'confirmed_text','title':item['title'],'claim_text':item['content'],
            'source_span':{**item['content_span'],'quote':item['content']},'contribution':'',
            'metric_definition':'','evidence_state':'needs_evidence','missing_items':'',**extra}


def evidence_values(**extra):
    return {'kind':'test','title':'Synthetic regression','excerpt':'Two synthetic failure cases were checked.',
            'locator':'tests/test_workflow.py:12','url':'https://example.test/commit/abc1234',
            'commit_hash':'abc1234','limitations':'Synthetic fixture only, no production measurement.',**extra}


def claim(database,context,key='claim',**extra):
    return save_claim(database,context['id'],claim_values(context,**extra),key)['claim']


def test_exact_continuous_manual_quote_and_addendum_have_distinct_provenance(database,context):
    item=claim(database,context)
    assert item['source_span']['quote']==context['text'][item['source_span']['start']:item['source_span']['end']]
    assert item['evidence_state']=='needs_evidence' and 'source_span_json' not in item
    addition=claim(database,context,'addendum',origin='manual_addendum',source_span=None,claim_text='本人另行补充的合成内容')
    assert addition['origin']=='manual_addendum' and addition['source_span'] is None
    assert database.execute('SELECT count(*) FROM model_job').fetchone()[0]==0


@pytest.mark.parametrize('mode',['wrong_quote','wrong_start','bool_offset','header','cross_end','addendum_span'])
def test_fabricated_or_cross_boundary_quotes_fail_with_zero_writes(database,context,mode):
    values=claim_values(context)
    span=values['source_span']
    if mode=='wrong_quote':span['quote']='Never present'
    if mode=='wrong_start':span['start']+=1
    if mode=='bool_offset':span['start']=True
    if mode=='header':values['source_span']={'start':0,'end':4,'quote':context['text'][:4]}
    if mode=='cross_end':span['end']+=2;span['quote']=context['text'][span['start']:span['end']]
    if mode=='addendum_span':values['origin']='manual_addendum'
    before=list(database.iterdump())
    with pytest.raises(CareerError):save_claim(database,context['id'],values,'bad')
    assert list(database.iterdump())==before


def test_claim_stale_observation_replay_and_mutation_never_rebind_frozen_version(database,context):
    original=claim(database,context)
    changed=save_claim(database,context['id'],claim_values(context,title='Later claim'),'edit',claim_id=original['id'],expected_revision=1)['claim']
    assert changed['revision']==2
    assert claim(database,context)==original
    before=list(database.iterdump())
    with pytest.raises(CareerConflict):save_claim(database,context['id'],claim_values(context),'stale',claim_id=original['id'],expected_revision=1)
    with pytest.raises(IdempotencyConflictError):claim(database,context,title='Changed request')
    assert list(database.iterdump())==before
    assert read_confirmed_context(database,context['id'])==context


def test_evidence_exists_without_promoting_truth_and_replacement_retains_old_content(database,context):
    item=claim(database,context)
    first=save_evidence(database,item['id'],1,evidence_values(),'evidence')
    assert claim_detail(database,item['id'])['claim']['evidence_state']=='needs_evidence'
    latest=save_evidence(database,item['id'],2,evidence_values(excerpt='New explicitly provided evidence.'),'replace',replaces_id=first['evidence']['id'])
    assert latest['claim_revision']==3
    detail=claim_detail(database,item['id'])
    assert [row['id'] for row in detail['evidence']]==[latest['evidence']['id']]
    old=claim_detail(database,item['id'],archived=True)['evidence'][0]
    assert old['excerpt']==first['evidence']['excerpt'] and old['archived']==1
    assert save_evidence(database,item['id'],1,evidence_values(),'evidence')==first
    with pytest.raises(sqlite3.IntegrityError):database.execute('UPDATE career_claim_evidence SET excerpt=? WHERE id=?',('overwrite',old['id']))


def test_evidence_cannot_move_between_claims_or_replace_an_archived_card(database,context):
    first=claim(database,context)
    second=claim(database,context,'second')
    old=save_evidence(database,first['id'],1,evidence_values(),'old')['evidence']
    before=list(database.iterdump())
    with pytest.raises(CareerConflict):save_evidence(database,second['id'],1,evidence_values(),'wrong',replaces_id=old['id'])
    assert list(database.iterdump())==before
    archive_evidence(database,old['id'],2,True,'archive')
    with pytest.raises(CareerConflict):save_evidence(database,first['id'],3,evidence_values(),'archived',replaces_id=old['id'])


@pytest.mark.parametrize('extra',[{'url':'http://example.test/x'},{'url':'https://u:p@example.test/x'},
                                  {'url':'https://example.test:0/x'},{'url':'https://example.test/a\u2003b'},
                                  {'locator':'C:/private/file.py'},{'locator':'../secrets.txt'},
                                  {'locator':'folder\\file.py'},{'commit_hash':'not-a-hash'}])
def test_unsafe_evidence_locations_rejected_without_any_write(database,context,extra):
    item=claim(database,context)
    before=list(database.iterdump())
    with pytest.raises(CareerError):save_evidence(database,item['id'],1,evidence_values(**extra),'bad')
    assert list(database.iterdump())==before


def test_archives_keep_records_cas_and_previews_exclude_archived_material(database,context):
    item=claim(database,context)
    evidence=save_evidence(database,item['id'],1,evidence_values(),'evidence')['evidence']
    archive_claim(database,item['id'],2,True,'archive')
    assert dossier_state(database)['claims']==[]
    assert dossier_state(database,archived=True)['claims'][0]['id']==item['id']
    with pytest.raises(CareerConflict):read_selected_context(database,context['id'],[item['id']],[evidence['id']])
    archive_claim(database,item['id'],3,False,'restore')
    archive_evidence(database,evidence['id'],4,True,'archive-evidence')
    with pytest.raises(CareerConflict):read_selected_context(database,context['id'],[item['id']],[evidence['id']])
    assert database.execute('SELECT count(*) FROM career_claim_evidence').fetchone()[0]==1


def test_jd_versions_and_explicit_selection_are_immutable_and_optional(database,context):
    revision=profile_metadata(database)['profile']['revision']
    values={'title':'Synthetic Agent role','organization':'Synthetic org','source_url':'https://example.test/jobs/1','body_text':'Build bounded agents.'}
    first=save_jd(database,values,revision,'jd-1')
    second=save_jd(database,{**values,'body_text':'Later role text.'},revision+1,'jd-2')
    assert second['jd']['parent_version_id']==first['jd']['id']
    assert read_jd(database,first['jd']['id'])['body_text']==values['body_text']
    assert save_jd(database,values,revision,'jd-1')==first
    select_jd(database,None,revision+2,'no-jd')
    assert dossier_state(database)['current_jd_version_id'] is None
    select_jd(database,first['jd']['id'],revision+3,'old-jd')
    with pytest.raises(sqlite3.IntegrityError):database.execute('UPDATE career_jd_version SET body_text=? WHERE id=?',('overwritten',first['jd']['id']))
    before=list(database.iterdump())
    with pytest.raises(CareerConflict):save_jd(database,values,revision,'stale')
    assert list(database.iterdump())==before


def test_preview_only_contains_selected_claims_and_evidence_without_whole_resume(database,context):
    one=claim(database,context)
    claim(database,context,'unselected',origin='manual_addendum',source_span=None,claim_text='UNSELECTED_PRIVATE_ADDITION')
    evidence=save_evidence(database,one['id'],1,evidence_values(),'evidence')['evidence']
    before=list(database.iterdump())
    selected=read_selected_context(database,context['id'],[one['id']],[evidence['id']])
    assert len(selected['context']['claims'])==1 and len(selected['context']['evidence'])==1
    assert 'UNSELECTED_PRIVATE_ADDITION' not in json.dumps(selected)
    assert 'experiences' not in selected['context'] and 'asset_id' not in selected['context']
    assert 0<selected['input_characters']<selected['input_limit']
    assert list(database.iterdump())==before


@pytest.mark.parametrize('claims,evidence',[([],[]),(['x']*4,[]),(['x','x'],[]),(['x'],['a']*11)])
def test_preview_selection_bounds(database,context,claims,evidence):
    before=list(database.iterdump())
    with pytest.raises(CareerError):read_selected_context(database,context['id'],claims,evidence)
    assert list(database.iterdump())==before


def test_large_preview_refuses_the_complete_selection_without_truncating_or_jobs(database,context):
    from app.core.model_budget import ModelInputError
    item=claim(database,context)
    identifiers=[]
    for index in range(10):
        result=save_evidence(database,item['id'],index+1,evidence_values(excerpt='x'*12000),f'large-{index}')
        identifiers.append(result['evidence']['id'])
    before=list(database.iterdump())
    with pytest.raises(ModelInputError):read_selected_context(database,context['id'],[item['id']],identifiers)
    assert list(database.iterdump())==before
    assert database.execute('SELECT count(*) FROM model_job').fetchone()[0]==0


def test_escaped_quote_and_focus_storage_budgets_fail_as_recoverable_errors(database):
    save_experience(database,{'kind':'project','section_label':'','title':'Synthetic controls','organization':'','role':'','period':'','content':'\x01'*20000,'sort_order':0},'controls')
    state=profile_metadata(database)
    version=confirm_experiences(database,state['profile']['revision'],state['experience_hash'],'version')['version_id']
    context=read_confirmed_context(database,version)
    before=list(database.iterdump())
    with pytest.raises(CareerError):claim(database,context)
    with pytest.raises(CareerError):save_focus(database,[str(index)+'\x01'*79 for index in range(10)],state['profile']['revision']+1,'directions')
    assert list(database.iterdump())==before


def test_snapshot_serialization_budget_fails_without_an_immutable_half_version(database):
    for index in range(5):save_experience(database,{'kind':'project','section_label':'','title':'x','organization':'','role':'','period':'','content':'\x01'*19980,'sort_order':index},f'controls-{index}')
    state=profile_metadata(database)
    before=list(database.iterdump())
    with pytest.raises(CareerError,match='结构化'):confirm_experiences(database,state['profile']['revision'],state['experience_hash'],'version')
    assert list(database.iterdump())==before


def test_training_focus_is_optional_without_wiki_or_learning_write(database,context):
    before={table:[tuple(row) for row in database.execute(f'SELECT * FROM {table}')] for table in ('wiki_topic','question','attempt','mastery_assessment','valid_review_pass')}
    revision=profile_metadata(database)['profile']['revision']
    save_focus(database,['Agent','RAG'],revision,'focus')
    assert dossier_state(database)['directions']==['Agent','RAG']
    for table,rows in before.items():assert [tuple(row) for row in database.execute(f'SELECT * FROM {table}')]==rows
    with pytest.raises(CareerError):save_focus(database,['Agent','Agent'],revision+1,'duplicate')


def test_dossier_complete_backup_includes_archived_evidence_and_old_jd(database,context,tmp_path,monkeypatch):
    item=claim(database,context)
    first=save_evidence(database,item['id'],1,evidence_values(),'evidence')['evidence']
    save_evidence(database,item['id'],2,evidence_values(title='Replacement'),'replacement',replaces_id=first['id'])
    revision=profile_metadata(database)['profile']['revision']
    for index in range(2):save_jd(database,{'title':f'Job {index}','organization':'','source_url':'','body_text':f'Role text {index}'},revision+index,f'jd-{index}')
    before={table:[tuple(row) for row in database.execute(f'SELECT * FROM {table} ORDER BY rowid')] for table in (*CAREER_DOSSIER_TABLES,*CAREER_PROFILE_TABLES,'idempotency_record','plugin_registry')}
    archive=export_learning_data(database,tmp_path/'dossier.zip',tmp_path/'media')
    verify_export(archive,tmp_path/'verified')
    monkeypatch.setenv('LEARNING_DATA_DIR',str(tmp_path/'active-elsewhere'))
    restore_backup(archive,tmp_path/'restored')
    with closing(connect_database(tmp_path/'restored/learning.db')) as db:
        for table,rows in before.items():assert [tuple(row) for row in db.execute(f'SELECT * FROM {table} ORDER BY rowid')]==rows


def test_v25_upgrade_keeps_manual_versions_and_registers_dossier_tables(tmp_path,monkeypatch):
    db=connect_database(tmp_path/'v25.db')
    with monkeypatch.context() as previous:
        previous.setattr('app.storage.migrations.CURRENT_VERSION',25)
        initialize_database(db)
    before={table:[tuple(row) for row in db.execute(f'SELECT * FROM {table} ORDER BY rowid')] for table in CAREER_PROFILE_TABLES}
    migrate(db)
    assert db.execute('SELECT max(version) FROM schema_version').fetchone()[0]==CURRENT_VERSION
    assert [tuple(row)[:-1] for row in db.execute('SELECT * FROM career_profile')]==before['career_profile']
    for table in CAREER_PROFILE_TABLES-{'career_profile'}:assert [tuple(row) for row in db.execute(f'SELECT * FROM {table}')]==before[table]
    owner=json.loads(db.execute("SELECT manifest_snapshot_json FROM plugin_registry WHERE plugin_id='career'").fetchone()[0])
    assert set(owner['owns_tables'])==CAREER_DOSSIER_TABLES|CAREER_PROFILE_TABLES
    db.close()


def test_http_dossier_domain_conflicts_are_definite_and_all_reads_query_only(tmp_path,monkeypatch):
    monkeypatch.setenv('LEARNING_DATA_DIR',str(tmp_path/'http'))
    with TestClient(app) as client:
        with closing(connect_database(app.state.database_path)) as db:
            save_experience(db,{'kind':'project','section_label':'','title':'Synthetic HTTP','organization':'','role':'','period':'','content':'Synthetic exact span','sort_order':0},'card')
            state=profile_metadata(db)
            version=confirm_experiences(db,state['profile']['revision'],state['experience_hash'],'resume')['version_id']
            frozen=read_confirmed_context(db,version)
        response=client.post('/api/career/claims',headers=HEADERS,json={**claim_values(frozen),'resume_version_id':version})
        assert response.status_code==200,response.text
        row=response.json()['claim']
        stale=client.patch('/api/career/claims/'+row['id'],headers={**HEADERS,'Idempotency-Key':'stale'},json={**claim_values(frozen),'resume_version_id':version,'expected_revision':2})
        assert stale.status_code==409 and stale.json()['request_state']=='failed'
        with closing(connect_database(app.state.database_path)) as db:before=list(db.iterdump())
        assert client.get('/api/career/materials').status_code==200
        assert client.get('/api/career/claims/'+row['id']).status_code==200
        page=client.get('/career/materials',params={'claim_id':row['id']})
        assert page.status_code==200 and '本人已核对' in page.text and '补充新版本' not in page.text,page.text
        assert 'dossier.js' in page.text and 'Synthetic exact span' in page.text
        preview=client.post('/api/career/materials/preview',headers=HEADERS,json={'resume_version_id':version,'claim_ids':[row['id']]})
        assert preview.status_code==200 and preview.headers['cache-control']=='no-store',preview.text
        with closing(connect_database(app.state.database_path)) as db:assert list(db.iterdump())==before


def test_disabled_career_api_preserves_module_identity_for_unknown_frozen_requests(tmp_path,monkeypatch):
    monkeypatch.setenv('LEARNING_DATA_DIR',str(tmp_path/'disabled-http'))
    with TestClient(app), closing(connect_database(app.state.database_path)) as db:
        db.execute("UPDATE plugin_registry SET desired_enabled=0 WHERE plugin_id='career'")
        db.commit()
    with TestClient(app) as client:
        for path in ('/api/career/claims','/api/career/resume-file/default'):
            result=client.post(path,headers=HEADERS,json={})
            assert result.status_code==404 and result.json().get('module_id')=='career',result.text
        page=client.get('/career/materials')
        assert page.status_code==404 and '求职档案模块当前不可用' in page.text
