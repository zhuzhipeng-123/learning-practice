"""Real internal continuation/feedback pipeline with synthetic external models only."""
import json
import sqlite3
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from app.adapters.agnes import AgnesError, AgnesRateLimitError
from app.core.idempotency import IdempotencyConflictError
from app.core.llm_config import get_module_config, save_module_config
from app.core.model_jobs import ModelJobError
from app.core.plugin_runtime import bind_runtime, release_runtime, runtime_for
from app.plugins.career_interview import sessions
from app.plugins.career_interview.continuation import (
    bounded_context,
    prepare_request,
    read_feedback,
    run_request,
)
from app.plugins.career_interview.errors import CareerInterviewConflict
from app.plugins.career_interview.feedback import validate_feedback
from tests import test_career_interviews as interviews
from tests.test_career_interviews import active, fact_rows, question


@pytest.fixture
def prepared(database):
    return interviews.prepared.__wrapped__(database)


def answer_first(database,prepared):
    saved,_,first,_=active(database,prepared)
    sessions.answer(database,saved['session_id'],1,first['turn_id'],'I measured two failure cases. I have no baseline artifact.','answer')
    return saved['session_id']


def feedback(context):
    user=next(row for row in reversed(context['turns']) if row['role']=='user')
    return {'observations':[{'kind':'evidence_gap','turn_id':user['id'],'quote':user['content'][:40],
        'comment':'Provide the baseline artifact; missing material is not a demonstrated knowledge error.',
        'claim_ids':[context['materials']['claims'][0]['id']],'evidence_ids':[]}],
        'knowledge_gaps':[{'observation_index':0,'summary':'Define a reproducible baseline.','topic_ids':[],'question_ids':[]}],
        'next_steps':['Record the baseline, data boundaries and failure cases.']}


class Model:
    def __init__(self,purpose='followup',hook=None,bad=None,error=None):self.calls=[];self.purpose=purpose;self.hook=hook;self.bad=bad;self.error=error
    def complete(self,messages,**kwargs):
        context=json.loads(messages[1]['content']);self.calls.append((context,messages,kwargs))
        if self.hook:self.hook(context)
        if self.error:raise self.error
        payload=feedback(context) if self.purpose=='feedback' else question(context,question='What would you change after turn '+str(context['turns'][-1]['ordinal'])+'?')
        if self.bad:self.bad(context,payload)
        return SimpleNamespace(content=json.dumps(payload),model='synthetic-continuation')


def test_followup_uses_frozen_answer_and_settings_replay_before_end(database,prepared):
    identifier=answer_first(database,prepared);facts=fact_rows(database)
    pending=prepare_request(database,identifier,'career_followup',2,None,'next')
    config=get_module_config(database,'career_followup');save_module_config(database,'career_followup',config['model'],'Later prompt',config['max_tokens'])
    model=Model();result=run_request(database,identifier,'career_followup',2,None,'next',model)
    context,messages,_=model.calls[0]
    assert context['conversation_revision']==2 and len(context['turns'])==2
    assert context['turns'][-1]['content'].startswith('I measured') and 'Later prompt' not in messages[0]['content']
    assert context['context_window']['omitted_turns']==0
    assert database.execute('SELECT owner_plugin_id FROM model_job WHERE id=?',(pending['job_id'],)).fetchone()[0]=='career_interview'
    assert sessions.status(database,identifier)['revision']==3 and result['ordinal']==3
    sessions.end(database,identifier,3,'end')
    assert run_request(database,identifier,'career_followup',2,None,'next',model)==result and len(model.calls)==1
    assert fact_rows(database)==facts
    with pytest.raises(IdempotencyConflictError):run_request(database,identifier,'career_feedback',2,None,'next',model)


def test_model_failure_keeps_answer_original_job_and_prompt(database,prepared):
    identifier=answer_first(database,prepared);bad=Model(error=AgnesError('Synthetic unavailable'))
    with pytest.raises(ModelJobError):run_request(database,identifier,'career_followup',2,None,'next',bad)
    original=dict(database.execute("SELECT * FROM model_request WHERE module='career_followup'").fetchone())
    assert sessions.status(database,identifier)['awaiting_followup']
    config=get_module_config(database,'career_followup');save_module_config(database,'career_followup',config['model'],'New settings',config['max_tokens'])
    good=Model();run_request(database,identifier,'career_followup',2,None,'next',good)
    current=dict(database.execute("SELECT * FROM model_request WHERE module='career_followup'").fetchone())
    assert current['input_json']==original['input_json'] and current['config_json']==original['config_json']
    assert database.execute("SELECT count(*) FROM career_interview_turn WHERE role='user'").fetchone()[0]==1
    assert database.execute("SELECT count(*) FROM model_job WHERE purpose='career_followup'").fetchone()[0]==1


def test_late_followup_does_not_append_after_end_or_newer_question(database,prepared):
    identifier=answer_first(database,prepared)
    late=Model(hook=lambda _:sessions.end(database,identifier,2,'end-during'))
    with pytest.raises(ModelJobError):run_request(database,identifier,'career_followup',2,None,'late',late)
    assert database.execute('SELECT count(*) FROM career_interview_turn').fetchone()[0]==2
    with pytest.raises(CareerInterviewConflict):run_request(database,identifier,'career_followup',2,None,'late',Model())


def test_two_followups_can_freeze_but_only_one_current_result_appends(database,prepared):
    identifier=answer_first(database,prepared)
    prepare_request(database,identifier,'career_followup',2,None,'late')
    run_request(database,identifier,'career_followup',2,None,'winner',Model())
    late=Model()
    with pytest.raises(CareerInterviewConflict):run_request(database,identifier,'career_followup',2,None,'late',late)
    assert not late.calls and database.execute('SELECT count(*) FROM career_interview_turn').fetchone()[0]==3


def test_feedback_is_separate_immutable_hidden_and_can_finish_after_new_answer(database,prepared):
    identifier=answer_first(database,prepared);facts=fact_rows(database)
    def advance(_):
        result=run_request(database,identifier,'career_followup',2,None,'next',Model())
        sessions.answer(database,identifier,3,result['turn_id'],'A newer answer is not in the old feedback.','new-answer')
    model=Model('feedback',hook=advance)
    result=run_request(database,identifier,'career_feedback',2,None,'feedback',model)
    assert result['conversation_revision']==2 and 'payload' not in result
    assert sessions.status(database,identifier)['revision']==4
    assert 'baseline artifact' not in json.dumps(sessions.status(database,identifier))
    revealed=sessions.reveal(database,identifier,4,'feedback','read',feedback_id=result['id'])
    assert revealed['feedback']['payload']['observations'][0]['kind']=='evidence_gap'
    assert revealed['feedback']['context_window']['included_last_ordinal']==2
    assert read_feedback(database,identifier,result['id'])=={k:result[k] for k in ('id','session_id','conversation_revision','created_at')}
    assert fact_rows(database)==facts
    for sql,args in [('UPDATE career_interview_feedback SET payload_json=? WHERE id=?',('{}',result['id'])),
                     ('DELETE FROM career_interview_feedback WHERE id=?',(result['id'],)),
                     ('INSERT OR REPLACE INTO career_interview_feedback SELECT * FROM career_interview_feedback WHERE id=?',(result['id'],))]:
        with pytest.raises(sqlite3.IntegrityError):database.execute(sql,args)
        database.rollback()


@pytest.mark.parametrize('mode',['assistant','missing_turn','wrong_quote','unknown_claim','unknown_evidence','unknown_topic','bool_index','correction_later','nul','surrogate','extra','steps'])
def test_feedback_rejects_false_bindings_and_bounds(database,prepared,mode):
    identifier=answer_first(database,prepared)
    context=bounded_context(database,sessions.session(database,identifier),'career_feedback',2,'job')
    payload=feedback(context);item=payload['observations'][0]
    if mode=='assistant':item['turn_id']=context['turns'][0]['id']
    elif mode=='missing_turn':item['turn_id']='absent'
    elif mode=='wrong_quote':item['quote']='Never said this'
    elif mode=='unknown_claim':item['claim_ids']=['unknown']
    elif mode=='unknown_evidence':item['evidence_ids']=['unknown']
    elif mode=='unknown_topic':payload['knowledge_gaps'][0]['topic_ids']=['invented']
    elif mode=='bool_index':payload['knowledge_gaps'][0]['observation_index']=True
    elif mode=='correction_later':item.update(kind='correction',prior_turn_id=item['turn_id'],prior_quote=item['quote'])
    elif mode=='nul':item['comment']='valid\0hidden'
    elif mode=='surrogate':item['comment']='\ud800'
    elif mode=='extra':payload['score']=100
    elif mode=='steps':payload['next_steps']=[]
    with pytest.raises(ModelJobError):validate_feedback(context,payload)


def test_feedback_one_repair_then_retry_preserves_job(database,prepared):
    identifier=answer_first(database,prepared)
    bad=Model('feedback',bad=lambda c,p:p['observations'][0].update(quote='Not real'))
    with pytest.raises(ModelJobError):run_request(database,identifier,'career_feedback',2,None,'feedback',bad)
    assert len(bad.calls)==2 and database.execute('SELECT count(*) FROM career_interview_feedback').fetchone()[0]==0
    good=Model('feedback');result=run_request(database,identifier,'career_feedback',2,None,'feedback',good)
    assert read_feedback(database,identifier,result['id'],include_content=True)['payload']['observations']
    assert database.execute("SELECT count(*) FROM model_job WHERE purpose='career_feedback'").fetchone()[0]==1


def test_explicit_past_feedback_after_end_keeps_original_scope_and_unanswered_flag(database,prepared):
    identifier=answer_first(database,prepared);run_request(database,identifier,'career_followup',2,None,'next',Model())
    sessions.end(database,identifier,3,'end')
    model=Model('feedback');result=run_request(database,identifier,'career_feedback',4,3,'summary',model)
    assert result['conversation_revision']==3 and model.calls[0][0]['context_window']['unanswered_assistant_ids']
    assert run_request(database,identifier,'career_feedback',4,3,'summary',model)==result and len(model.calls)==1


def test_parent_runtime_cannot_adopt_late_followup(database,prepared):
    identifier=answer_first(database,prepared);runtime=runtime_for(database)
    def rebind(_):release_runtime(database);bind_runtime(database,runtime)
    model=Model(hook=rebind)
    try:
        with pytest.raises((RuntimeError,ModelJobError)):run_request(database,identifier,'career_followup',2,None,'next',model)
        assert database.execute('SELECT count(*) FROM career_interview_turn').fetchone()[0]==2
    finally:release_runtime(database);bind_runtime(database,runtime)


def test_shared_429_defers_same_request_without_second_call(database,prepared):
    identifier=answer_first(database,prepared);retry=datetime.now(UTC)+timedelta(minutes=2)
    bad=Model(error=AgnesRateLimitError('Synthetic rate limit',retry_at=retry))
    with pytest.raises(ModelJobError):run_request(database,identifier,'career_followup',2,None,'next',bad)
    good=Model()
    with pytest.raises(ModelJobError):run_request(database,identifier,'career_followup',2,None,'next',good)
    assert not good.calls and sessions.status(database,identifier)['awaiting_followup']


def test_window_omits_whole_old_pairs_and_preserves_latest_full_answer(database,prepared):
    identifier=answer_first(database,prepared)
    for index in range(21):
        revision=2+index*2
        following=run_request(database,identifier,'career_followup',revision,None,'next-'+str(index),Model())
        sessions.answer(database,identifier,revision+1,following['turn_id'],str(index)+'x'*19990,'answer-'+str(index))
    context=bounded_context(database,sessions.session(database,identifier),'career_feedback',44,'job')
    window=context['context_window']
    assert window['omitted_turns']>4 and len(context['turns'])<40
    assert context['turns'][0]['role']=='assistant' and context['turns'][-1]['role']=='user'
    assert context['turns'][-1]['content']=='20'+'x'*19990 and context['turns'][-1]['ordinal']==44
    assert window['omitted_ordinal_range']==[1,window['included_first_ordinal']-1]
    assert all(row['reply_to_turn_id']==context['turns'][i-1]['id'] for i,row in enumerate(context['turns']) if i)
    repeated=Model(bad=lambda c,p:p.update(question='How did you verify the workflow recovery?'))
    with pytest.raises(ModelJobError,match='完全重复'):run_request(database,identifier,'career_followup',44,None,'repeat-omitted',repeated)
    assert database.execute('SELECT count(*) FROM career_interview_turn').fetchone()[0]==44


def test_latest_pair_budget_rejection_keeps_answer_and_creates_no_job(database,prepared):
    from app.core.model_budget import ModelInputError
    from app.plugins.career.dossier import save_claim, save_evidence, save_jd
    from app.plugins.career.profiles import profile_metadata
    career,selection,version=prepared
    claim=save_claim(database,version['id'],{'origin':'manual_addendum','title':'Large synthetic claim','claim_text':'c'*20000,
        'source_span':None,'contribution':'r'*4000,'metric_definition':'m'*4000,'evidence_state':'needs_evidence','missing_items':'i'*4000},'large-claim')['claim']
    eids=[]
    for index in range(3):
        result=save_evidence(database,claim['id'],index+1,{'kind':'test','title':'Material '+str(index),'excerpt':'e'*12000,
            'locator':'','url':'','commit_hash':'','limitations':'l'*4000},'large-e-'+str(index))
        eids.append(result['evidence']['id'])
    jd=save_jd(database,{'title':'Synthetic role','organization':'','source_url':'','body_text':'j'*26000},profile_metadata(database)['profile']['revision'],'large-jd')['jd']
    selected={**selection,'experience_ids':[],'claim_ids':[claim['id']],'evidence_ids':eids,'jd_version_id':jd['id']}
    preview=sessions.preview(database,career,selected)
    saved=sessions.start(database,career,selected,'',preview['fingerprint'],'large-start')
    from tests.test_career_interviews import Model as OpeningModel
    first=sessions.run_opening(database,saved['session_id'],OpeningModel())
    sessions.answer(database,saved['session_id'],1,first['turn_id'],'a'*20000,'large-answer')
    before=list(database.iterdump())
    with pytest.raises(ModelInputError,match='回答已保存'):prepare_request(database,saved['session_id'],'career_followup',2,None,'large-followup')
    assert list(database.iterdump())==before
    assert database.execute("SELECT length(content) FROM career_interview_turn WHERE role='user'").fetchone()[0]==20000


def test_http_resumable_model_failure_bool_rejection_and_hidden_feedback(tmp_path,monkeypatch):
    from contextlib import closing

    from fastapi.testclient import TestClient

    from app.main import app
    from app.storage.database import connect_database
    headers={'X-Requested-With':'learning-practice','Idempotency-Key':'followup-http'}
    with TestClient(app) as client:
        with closing(connect_database(tmp_path/'app-data'/'learning.db')) as db:
            materials=interviews.prepared.__wrapped__(db);identifier=answer_first(db,materials)
            before=list(db.iterdump())
        base='/api/career/interviews/'+identifier
        response=client.post(base+'/followup',headers=headers,json={'expected_revision':True})
        assert response.status_code==422
        with closing(connect_database(tmp_path/'app-data'/'learning.db')) as db:assert list(db.iterdump())==before
        monkeypatch.setattr('app.core.model_execution.client_for_config',lambda _:Model(error=AgnesError('Synthetic outage')))
        payload={'expected_revision':2,'conversation_revision':None}
        result=client.post(base+'/followup',headers=headers,json=payload)
        assert result.status_code==502 and result.json()['request_state']=='pending'
        monkeypatch.setattr('app.core.model_execution.client_for_config',lambda _:Model())
        result=client.post(base+'/followup',headers=headers,json=payload)
        assert result.status_code==200,result.text
        monkeypatch.setattr('app.core.model_execution.client_for_config',lambda _:Model('feedback'))
        result=client.post(base+'/feedback',headers={**headers,'Idempotency-Key':'feedback-http'},json={'expected_revision':3,'conversation_revision':2})
        assert result.status_code==200 and 'payload' not in result.json(),result.text
        with closing(connect_database(tmp_path/'app-data'/'learning.db')) as db:before=list(db.iterdump())
        for url in (base+'/status','/career/interviews/'+identifier):
            result=client.get(url);assert result.status_code==200 and 'Define a reproducible baseline' not in result.text and 'I measured two failure cases' not in result.text
        with closing(connect_database(tmp_path/'app-data'/'learning.db')) as db:assert list(db.iterdump())==before


def test_feedback_history_pagination_keeps_all_old_records_readable(database,prepared):
    identifier=answer_first(database,prepared);ids=[]
    for index in range(21):ids.append(run_request(database,identifier,'career_feedback',2,None,'feedback-'+str(index),Model('feedback'))['id'])
    before=list(database.iterdump())
    latest=sessions.status(database,identifier);oldest=sessions.status(database,identifier,feedback_page=2)
    assert latest['feedback_total']==21 and latest['feedback_page_count']==2 and len(latest['feedbacks'])==20
    assert [row['id'] for row in oldest['feedbacks']]==[ids[0]]
    assert sessions.status(database,identifier,feedback_page=999)['feedback_page']==2
    assert list(database.iterdump())==before
    assert sessions.reveal(database,identifier,2,'feedback','old-read',feedback_id=ids[0])['feedback']['payload']['observations']


def test_valid_correction_cites_earlier_user_in_same_frozen_window(database,prepared):
    identifier=answer_first(database,prepared)
    next_question=run_request(database,identifier,'career_followup',2,None,'next',Model())
    sessions.answer(database,identifier,3,next_question['turn_id'],'I correct my earlier baseline description.','corrected')
    context=bounded_context(database,sessions.session(database,identifier),'career_feedback',4,'job')
    payload=feedback(context);first_user=context['turns'][1]
    payload['observations'][0].update(kind='correction',prior_turn_id=first_user['id'],prior_quote=first_user['content'][:40])
    assert validate_feedback(context,payload)==payload


def test_nonempty_feedback_disabled_backup_restores_all_private_records(database,prepared,tmp_path):
    from contextlib import closing

    from app.core.exports import export_learning_data, verify_export
    from app.storage.database import connect_database
    from app.storage.ownership_schema import CAREER_INTERVIEW_TABLES
    from scripts.restore_backup import restore_backup
    identifier=answer_first(database,prepared)
    run_request(database,identifier,'career_feedback',2,None,'summary',Model('feedback'))
    database.execute("UPDATE plugin_registry SET desired_enabled=0 WHERE plugin_id='career_interview'");database.commit()
    before={table:[tuple(row) for row in database.execute('SELECT * FROM '+table+' ORDER BY rowid')] for table in CAREER_INTERVIEW_TABLES}
    archive=export_learning_data(database,tmp_path/'backup.zip',tmp_path/'media');verify_export(archive,tmp_path/'verify')
    restore_backup(archive,tmp_path/'restored')
    with closing(connect_database(tmp_path/'restored/learning.db')) as db:
        for table,rows in before.items():assert [tuple(row) for row in db.execute('SELECT * FROM '+table+' ORDER BY rowid')]==rows


def test_v27_upgrade_keeps_nonempty_session_answers_frozen_settings_and_disabled_state(database,prepared):
    from app.storage.migrations import migrate
    from tests.helpers import remove_migrations_after
    identifier=answer_first(database,prepared)
    remove_migrations_after(database,27);database.execute('DELETE FROM schema_version WHERE version>27')
    database.execute("UPDATE plugin_registry SET desired_enabled=0 WHERE plugin_id='career_interview'");database.commit()
    before={table:[tuple(row) for row in database.execute('SELECT * FROM '+table+' ORDER BY rowid')]
        for table in ('career_interview_session','career_interview_turn','model_request','llm_module_settings')}
    migrate(database,backup=False)
    for table,rows in before.items():assert [tuple(row) for row in database.execute('SELECT * FROM '+table+' ORDER BY rowid')]==rows
    assert sessions.status(database,identifier)['revision']==2
    assert database.execute("SELECT desired_enabled FROM plugin_registry WHERE plugin_id='career_interview'").fetchone()[0]==0
    owner=json.loads(database.execute("SELECT manifest_snapshot_json FROM plugin_registry WHERE plugin_id='career_interview'").fetchone()[0])
    assert set(owner['model_purposes'])=={'career_opening','career_followup','career_feedback'}
