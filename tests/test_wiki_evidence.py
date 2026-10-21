"""State projections use learning facts without exposing or rewriting evidence."""
import json
from contextlib import closing
from datetime import UTC, datetime, timedelta
from time import perf_counter

import pytest
from fastapi.testclient import TestClient

from app.learning.learning_clock import local_date
from app.main import app
from app.plugins.wiki.evidence import BUCKETS, project_questions, topic_summaries, wiki_evidence
from app.plugins.wiki.services.topics import create_topic, link_question
from app.storage.database import connect_database
from app.storage.ids import new_id
from tests.test_wiki_classification import publish_paths

NOW = datetime(2026,10,20,8,tzinfo=UTC)


def context(db,question_id,version_id=None):
    return db.execute('SELECT v.* FROM question q JOIN question_version v ON v.id=COALESCE(?,q.current_version_id) '
                       'WHERE q.id=?',(version_id,question_id)).fetchone()


def task(db,question_id,at=NOW,version_id=None):
    version = context(db,question_id,version_id)
    timestamp = at.isoformat() if isinstance(at,datetime) else at
    db.execute("INSERT OR IGNORE INTO daily_plan(id,plan_date,timezone,created_at) VALUES ('evidence-plan','2026-10-20','Asia/Shanghai',?)",
               (NOW.isoformat(),))
    task_id = new_id('task')
    db.execute("INSERT INTO task VALUES (?,?,?,?,'review','added','completed',?,?,?,NULL)",
               (task_id,'evidence-plan',question_id,version['id'],timestamp,timestamp,timestamp))
    return task_id


def attempt(db,question_id,at=NOW,*,answer='PRIVATE STUDENT ANSWER',code=None,version_id=None,round_id=None,draft=False):
    task_id = task(db,question_id,at,version_id)
    version = context(db,question_id,version_id)
    timestamp = at.isoformat() if isinstance(at,datetime) else at
    attempt_id = new_id('attempt')
    db.execute('INSERT INTO attempt(id,task_id,question_version_id,review_round_id,entry_mode,started_at,submitted_at,'
               'activity_date,answer_text,code_self_result,note,request_key) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',
               (attempt_id,task_id,version['id'],round_id,'review',timestamp,None if draft else timestamp,
                local_date(at).isoformat() if isinstance(at,datetime) else '2026-10-20',answer,code,'PRIVATE NOTE',attempt_id))
    return attempt_id


def evaluate(db,attempt_id,verdict,*,at=NOW,adopted=True,human=False):
    evaluation_id = new_id('evaluation')
    if adopted:
        db.execute('UPDATE evaluation SET adopted=0 WHERE attempt_id=?',(attempt_id,))
    db.execute("INSERT INTO evaluation VALUES (?,?,'complete',?,'PRIVATE SCORING DETAILS','fake','frozen','frozen',?,NULL,?,?)",
               (evaluation_id,attempt_id,verdict,at.isoformat(),int(adopted),int(human)))
    return evaluation_id


def mastery(db,question_id,at=NOW,*,attempt_id=None,version_id=None,level='partial'):
    mastery_id = new_id('mastery')
    db.execute('INSERT INTO mastery_assessment VALUES (?,?,?,?,?,?,?)',
               (mastery_id,question_id,context(db,question_id,version_id)['review_basis_id'],attempt_id,
                level,mastery_id,at.isoformat()))
    return mastery_id


def review(db,question_id,at=NOW,*,version_id=None,status='active',reason=None):
    round_id = new_id('round')
    db.execute('INSERT INTO review_round VALUES (?,?,?,?,?,?,?,?)',
               (round_id,question_id,context(db,question_id,version_id)['review_basis_id'],status,'synthetic',
                at.isoformat(),at.isoformat() if status!='active' else None,reason))
    return round_id


def new_version(db,question_id,*,same_basis=False,current=True):
    old = context(db,question_id)
    values = list(old)
    values[0] = new_id('version')
    values[8] = new_id('hash')
    if not same_basis:
        values[3] = new_id('basis')
        values[5] = 'NEW PRIVATE REFERENCE'
        db.execute('INSERT INTO review_basis VALUES (?,?,?,?)',(values[3],question_id,new_id('basis_hash'),NOW.isoformat()))
    db.execute('INSERT INTO question_version VALUES ('+','.join('?' for _ in values)+')',values)
    if current:
        db.execute('UPDATE question SET current_version_id=? WHERE id=?',(values[0],question_id))
    return values[0]


def dialogue(db,question_id,*,version_id=None,at=NOW):
    task_id = task(db,question_id,at,version_id)
    session = new_id('session')
    db.execute("INSERT INTO interview_session VALUES (?,?,?,'active',?,NULL)",
               (session,task_id,context(db,question_id,version_id)['id'],at.isoformat()))
    db.execute("INSERT INTO interview_turn VALUES (?,?,'user','PRIVATE INTERVIEW ANSWER',?)",
               (new_id('turn'),session,at.isoformat()))
    return session


def projected(db,question_id):
    return project_questions(db,[question_id],now=NOW)[question_id]


@pytest.mark.parametrize('mode,bucket',[
    ('fresh','unseen'),('draft','unseen'),('answer','pending'),('explicit_unable','reinforce'),
    ('code_cannot','reinforce'),('code_can','positive_self'),('aligned_model','positive_assessed'),
    ('aligned_human','positive_assessed'),('needs_review','reinforce'),('unable_to_assess','uncertain'),
    ('unadopted','pending'),('membership','reinforce'),('dialogue','pending'),('exposure','unseen'),
])
def test_state_matrix_preserves_evidence_kinds_and_never_returns_answers(database,mode,bucket):
    question_id = publish_paths(database,['八股 > Agent'],kind='code' if mode.startswith('code') else 'theory')[0]['id']
    if mode == 'draft':
        attempt(database,question_id,draft=True)
    elif mode in {'answer','explicit_unable','code_cannot','code_can','aligned_model','aligned_human','needs_review','unable_to_assess','unadopted'}:
        record = attempt(database,question_id,answer=None if mode=='explicit_unable' else 'PRIVATE STUDENT ANSWER',
                           code={'code_cannot':'cannot_solve','code_can':'can_solve'}.get(mode))
        if mode=='explicit_unable':
            mastery(database,question_id,attempt_id=record,level='unknown')
        elif mode in {'aligned_model','aligned_human','needs_review','unable_to_assess','unadopted'}:
            evaluate(database,record,'aligned' if mode in {'aligned_model','aligned_human','unadopted'} else mode,
                      adopted=mode!='unadopted',human=mode=='aligned_human')
    elif mode=='membership':
        review(database,question_id)
    elif mode=='dialogue':
        dialogue(database,question_id)
    elif mode=='exposure':
        database.execute('INSERT INTO question_exposure VALUES (?,?)',(question_id,(NOW-timedelta(hours=2)).isoformat()))
    database.commit()
    before = list(database.iterdump())
    row = projected(database,question_id)
    assert row['bucket'] == bucket
    assert 'PRIVATE' not in json.dumps(row) and 'Reference' not in json.dumps(row)
    assert 'answer_text' not in json.dumps(row) and 'reference_text' not in json.dumps(row)
    assert list(database.iterdump()) == before
    if mode=='code_can':
        assert row['label']=='自评会做' and row['review']['criteria_met'] is False
    if mode=='explicit_unable':
        assert row['evidence']['mastery_level']=='unknown'
    if mode.startswith('aligned'):
        assert ('本人' in row['label']) == (mode=='aligned_human')


def test_late_old_evaluation_never_replaces_newer_submitted_answer(database):
    question_id = publish_paths(database,['八股 > Agent'])[0]['id']
    older = attempt(database,question_id,NOW-timedelta(days=2))
    newer = attempt(database,question_id,NOW-timedelta(days=1))
    evaluate(database,older,'needs_review',at=NOW)
    database.commit()
    row = projected(database,question_id)
    assert row['bucket']=='pending' and row['evidence']['attempt_id']==newer


@pytest.mark.parametrize('tie', [False,True])
def test_latest_attempt_uses_exact_utc_then_rowid(database,tie):
    question_id = publish_paths(database,['八股 > Agent'])[0]['id']
    newest = attempt(database,question_id,NOW-timedelta(microseconds=1))
    older = attempt(database,question_id,NOW-timedelta(microseconds=1 if tie else 2))
    evaluate(database,newest,'aligned')
    evaluate(database,older,'needs_review')
    database.commit()
    row = projected(database,question_id)
    assert row['evidence']['attempt_id']==(older if tie else newest)
    assert row['bucket']==('reinforce' if tie else 'positive_assessed')


def test_offset_dates_are_compared_as_utc_not_lexical_text(database):
    question_id = publish_paths(database,['八股 > Agent'])[0]['id']
    later = attempt(database,question_id,'2026-10-20T01:00:00+00:00')
    early = attempt(database,question_id,'2026-10-20T08:00:00+08:00')
    evaluate(database,later,'aligned')
    evaluate(database,early,'needs_review')
    database.commit()
    assert projected(database,question_id)['evidence']['attempt_id']==later


@pytest.mark.parametrize('offset,expected', [(-1,'positive_assessed'),(0,'reinforce'),(1,'reinforce')])
def test_independent_mastery_only_takes_priority_when_not_older_than_answer(database,offset,expected):
    question_id = publish_paths(database,['八股 > Agent'])[0]['id']
    record = attempt(database,question_id,NOW-timedelta(hours=1))
    evaluate(database,record,'aligned')
    mastery_id = mastery(database,question_id,NOW-timedelta(hours=1)+timedelta(microseconds=offset))
    database.commit()
    row = projected(database,question_id)
    assert row['bucket']==expected
    if expected=='reinforce':
        assert row['evidence']['mastery_id']==mastery_id and row['evidence']['attempt_id'] is None


def test_only_null_answer_with_linked_mastery_is_explicit_unable(database):
    question_id = publish_paths(database,['八股 > Agent'])[0]['id']
    record = attempt(database,question_id,answer='')
    mastery(database,question_id,attempt_id=record)
    database.commit()
    assert projected(database,question_id)['bucket']=='pending'
    database.execute('UPDATE attempt SET answer_text=NULL WHERE id=?',(record,))
    database.commit()
    assert projected(database,question_id)['evidence']['kind']=='explicit_unable'


@pytest.mark.parametrize('same_basis,expected', [(True,'positive_assessed'),(False,'unseen')])
def test_current_version_pointer_and_basis_control_evidence_reuse(database,same_basis,expected):
    question_id = publish_paths(database,['八股 > Agent'])[0]['id']
    older = context(database,question_id)['id']
    record = attempt(database,question_id,NOW-timedelta(days=1))
    evaluate(database,record,'aligned')
    new_version(database,question_id,same_basis=same_basis)
    database.commit()
    row = projected(database,question_id)
    assert row['bucket']==expected
    database.execute('UPDATE question SET current_version_id=? WHERE id=?',(older,question_id))
    database.commit()
    assert projected(database,question_id)['bucket']=='positive_assessed'


def test_old_basis_mastery_and_late_old_pass_do_not_set_current_bucket(database):
    question_id = publish_paths(database,['八股 > Agent'])[0]['id']
    old_version = context(database,question_id)['id']
    new_version(database,question_id)
    record = attempt(database,question_id)
    mastery(database,question_id,NOW+timedelta(days=1),version_id=old_version)
    database.commit()
    row = projected(database,question_id)
    assert row['bucket']=='pending' and row['evidence']['attempt_id']==record
    assert row['old_basis_evidence'] is True


def test_current_version_dialogue_is_not_hidden_by_old_basis_learning(database):
    question_id = publish_paths(database,['八股 > Agent'])[0]['id']
    older = attempt(database,question_id,NOW-timedelta(days=1))
    evaluate(database,older,'aligned')
    new_version(database,question_id)
    session = dialogue(database,question_id)
    database.commit()
    row = projected(database,question_id)
    assert row['bucket']=='pending' and row['evidence']['kind']=='interview_dialogue'
    assert row['evidence']['session_id']==session and row['old_basis_evidence'] is True
    assert database.execute('SELECT count(*) FROM valid_review_pass').fetchone()[0]==0


def add_passes(db,question_id,round_id,dates,*,version_id=None):
    for at in dates:
        record = attempt(db,question_id,at,round_id=round_id,version_id=version_id)
        evaluate(db,record,'aligned',at=at,human=True)
        db.execute('INSERT INTO valid_review_pass VALUES (?,?,?,?,?)',
                    (new_id('pass'),round_id,record,local_date(at).isoformat(),at.isoformat()))


def test_new_current_round_wins_over_old_completed_round(database):
    question_id = publish_paths(database,['八股 > Agent'])[0]['id']
    old = review(database,question_id,NOW-timedelta(days=30),status='ended',reason='criteria_met')
    add_passes(database,question_id,old,[NOW-timedelta(days=days) for days in (29,27,25,23,20)])
    active = review(database,question_id,NOW-timedelta(days=10))
    database.commit()
    row = projected(database,question_id)
    assert row['review']['state']=='active' and row['review']['round_id']==active
    assert row['review']['valid_date_count']==0 and not row['review']['criteria_met']


def test_completed_requires_saved_criteria_and_valid_fact_span_without_recomputation(database):
    question_id = publish_paths(database,['八股 > Agent'])[0]['id']
    active = review(database,question_id,NOW-timedelta(days=20))
    dates = [NOW-timedelta(days=days) for days in (19,17,15,13,10)]
    add_passes(database,question_id,active,dates)
    database.commit()
    before = list(database.iterdump())
    assert projected(database,question_id)['review']['state']=='active'
    assert list(database.iterdump())==before
    database.execute("UPDATE review_round SET status='ended',end_reason='criteria_met' WHERE id=?",(active,))
    database.commit()
    row = projected(database,question_id)
    assert row['review']['state']=='criteria_met' and row['review']['valid_date_count']==5
    database.execute('DELETE FROM valid_review_pass WHERE review_round_id=? AND activity_date=?',
                      (active,local_date(dates[-1]).isoformat()))
    database.commit()
    assert projected(database,question_id)['review']['state']=='needs_check'


def test_active_old_basis_stays_separate_from_current_learning_and_material(database):
    question_id = publish_paths(database,['八股 > Agent'])[0]['id']
    old = context(database,question_id)['id']
    old_round = review(database,question_id,NOW-timedelta(days=20))
    new_version(database,question_id)
    record = attempt(database,question_id)
    evaluate(database,record,'unable_to_assess')
    database.execute("UPDATE question SET source_status='missing_pending' WHERE id=?",(question_id,))
    database.execute("UPDATE question_version SET material_status='media_required' WHERE id=?",(context(database,question_id)['id'],))
    database.commit()
    row = projected(database,question_id)
    assert row['bucket']=='uncertain' and row['review']['state']=='old_basis_active'
    assert row['review']['old_round_id']==old_round and row['material']['practice_eligible'] is False
    assert row['current_version_id']!=old


def test_without_active_round_latest_started_round_wins_over_later_end_time(database):
    question_id = publish_paths(database,['八股 > Agent'])[0]['id']
    old = review(database,question_id,NOW-timedelta(days=30),status='ended',reason='criteria_met')
    recent = review(database,question_id,NOW-timedelta(days=10),status='ended',reason='version_replaced')
    database.execute('UPDATE review_round SET ended_at=? WHERE id=?',((NOW+timedelta(days=3)).isoformat(),old))
    database.commit()
    row = projected(database,question_id)
    assert row['review']['round_id']==recent and row['review']['state']=='not_joined'


def test_null_draft_with_mastery_and_invalid_submission_time_never_claim_success(database):
    question_id = publish_paths(database,['八股 > Agent'])[0]['id']
    draft = attempt(database,question_id,answer=None,draft=True)
    mastery(database,question_id,attempt_id=draft)
    database.commit()
    assert projected(database,question_id)['bucket']=='unseen'
    record = attempt(database,question_id,'invalid date')
    evaluate(database,record,'aligned')
    database.commit()
    row = projected(database,question_id)
    assert row['bucket']=='pending' and row['evidence']['kind']=='invalid_time'


def test_all_three_exposure_tables_use_exact_24_hours_and_ignore_future_records(database):
    pool = publish_paths(database,['八股 > Agent']*3)
    first,second,third = [row['id'] for row in pool]
    database.execute('INSERT INTO question_exposure VALUES (?,?)',(first,(NOW-timedelta(hours=24)).isoformat()))
    answer = attempt(database,second,draft=True)
    database.execute('UPDATE attempt SET answer_exposed_at=? WHERE id=?',((NOW-timedelta(hours=23)).isoformat(),answer))
    other = attempt(database,third,draft=True)
    database.execute('INSERT INTO answer_exposure VALUES (?,?)',(other,(NOW-timedelta(hours=1)).isoformat()))
    database.execute('INSERT INTO question_exposure VALUES (?,?)',(third,(NOW+timedelta(days=50)).isoformat()))
    database.commit()
    rows = project_questions(database,[first,second,third],now=NOW)
    assert not rows[first]['exposure']['recent'] and rows[first]['exposure']['has_history']
    assert rows[second]['exposure']['recent'] and rows[third]['exposure']['recent']
    assert rows[third]['exposure']['future_ignored']==1
    assert rows[third]['exposure']['last_at']==(NOW-timedelta(hours=1)).isoformat()


def test_tree_and_global_deduplicate_shared_questions_without_dropping_unavailable_material(database):
    pool = publish_paths(database,['八股 > Agent']*3)
    root = create_topic(database,'Root','root')
    child = create_topic(database,'Child','child',parent_id=root['id'])
    neighbor = create_topic(database,'Neighbor','neighbor')
    root = link_question(database,root['id'],pool[0]['id'],root['version'],'root-link')
    child = link_question(database,child['id'],pool[0]['id'],child['version'],'shared-link')
    link_question(database,child['id'],pool[1]['id'],child['version'],'child-link')
    link_question(database,neighbor['id'],pool[2]['id'],neighbor['version'],'neighbor-link')
    database.execute("UPDATE question SET source_status='source_deleted' WHERE id=?",(pool[1]['id'],))
    record = attempt(database,pool[0]['id'])
    evaluate(database,record,'aligned')
    database.commit()
    summaries = topic_summaries(database,[None,root['id'],child['id']],now=NOW)
    assert summaries[None]['total_unique']==3
    assert summaries[root['id']]['total_unique']==summaries[child['id']]['total_unique']==2
    assert summaries[root['id']]['positive_assessed']==1 and summaries[root['id']]['material_unavailable']==1
    for summary in summaries.values():
        assert sum(summary[bucket] for bucket in BUCKETS)==summary['total_unique']
    assert wiki_evidence(database,root['id'],now=NOW,group='positive')['total_filtered']==1


def test_metadata_get_is_query_only_and_leaves_expired_tasks_and_jobs_unchanged(monkeypatch):
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources',list)
    with TestClient(app) as client, closing(connect_database(app.state.database_path)) as db:
        question_id = publish_paths(db,['八股 > Agent'])[0]['id']
        topic = create_topic(db,'Root','root')
        link_question(db,topic['id'],question_id,topic['version'],'link')
        record = attempt(db,question_id)
        old_task = db.execute('SELECT task_id FROM attempt WHERE id=?',(record,)).fetchone()[0]
        db.execute("UPDATE task SET status='pending' WHERE id=?",(old_task,))
        db.execute("UPDATE daily_plan SET plan_date='2026-09-01' WHERE id='evidence-plan'")
        from app.core.model_jobs import create_job
        create_job(db,'pending-eval','pending-eval','theory_evaluation',NOW.isoformat())
        db.execute('INSERT INTO evaluation_job_target VALUES (?,?)',('pending-eval',record))
        db.commit()
        before = list(db.iterdump())
        db.execute('PRAGMA query_only=ON')
        assert wiki_evidence(db,topic['id'],now=NOW)['summary']['pending']==1
        db.execute('PRAGMA query_only=OFF')
        for _ in range(2):
            response = client.get('/api/wiki/evidence',params={'topic_id':topic['id']})
            assert response.status_code==200 and response.headers['cache-control']=='no-store'
            row = response.json()['items'][0]
            assert row['evaluation_job']=={'id':'pending-eval','status':'pending'}
            assert 'PRIVATE' not in response.text and 'Reference' not in response.text
        assert list(db.iterdump())==before


def test_search_only_matches_prompt_and_category_not_saved_answers_or_reference(database):
    question_id = publish_paths(database,['八股 > Agent'])[0]['id']
    topic = create_topic(database,'Topic','topic')
    link_question(database,topic['id'],question_id,topic['version'],'link')
    attempt(database,question_id,answer='PRIVATE SEARCH KEYWORD')
    database.commit()
    assert wiki_evidence(database,topic['id'],now=NOW,term='Agent')['total_filtered']==1
    assert wiki_evidence(database,topic['id'],now=NOW,term='Explain')['total_filtered']==1
    assert wiki_evidence(database,topic['id'],now=NOW,term='Reference')['total_filtered']==0
    assert wiki_evidence(database,topic['id'],now=NOW,term='PRIVATE')['total_filtered']==0


@pytest.mark.parametrize('size', [500,5000])
def test_projection_scale_has_fixed_query_count_and_records_elapsed_time(database,size):
    topic = create_topic(database,'Scale','scale')
    ids = [f'scale-question-{number}' for number in range(size)]
    database.executemany("INSERT INTO question(id,question_type,source_kind,current_version_id,created_at) VALUES (?,'code','derived',?,?)",
                         [(value,f'version-{value}',NOW.isoformat()) for value in ids])
    database.executemany('INSERT INTO review_basis VALUES (?,?,?,?)',
                         [(f'basis-{value}',value,f'hash-{value}',NOW.isoformat()) for value in ids])
    database.executemany("INSERT INTO question_version VALUES (?,?,NULL,?,?,'PRIVATE REFERENCE','Scale','complete',?,NULL,?)",
                         [(f'version-{value}',value,f'basis-{value}',f'Question {value}',f'content-{value}',NOW.isoformat()) for value in ids])
    database.execute("INSERT INTO daily_plan(id,plan_date,timezone,created_at) VALUES ('scale-plan','2026-10-20','Asia/Shanghai',?)",(NOW.isoformat(),))
    database.executemany("INSERT INTO task(id,plan_id,question_id,question_version_id,origin,target_kind,status,created_at) "
                         "VALUES (?,'scale-plan',?,?,'review','added','completed',?)",
                         [(f'task-{value}',value,f'version-{value}',NOW.isoformat()) for value in ids])
    database.executemany("INSERT INTO attempt(id,task_id,question_version_id,entry_mode,started_at,submitted_at,code_self_result) "
                         "VALUES (?,?,?,'review',?,?,'can_solve')",
                         [(f'attempt-{value}',f'task-{value}',f'version-{value}',NOW.isoformat(),NOW.isoformat()) for value in ids])
    database.executemany("INSERT INTO wiki_topic_question VALUES (?,?,'manual','',1,?,?)",
                         [(topic['id'],value,NOW.isoformat(),NOW.isoformat()) for value in ids])
    database.commit()
    statements = []
    database.set_trace_callback(statements.append)
    started = perf_counter()
    data = wiki_evidence(database,topic['id'],now=NOW)
    elapsed = perf_counter()-started
    database.set_trace_callback(None)
    queries = [sql for sql in statements if sql.lstrip().upper().startswith(('SELECT','WITH'))]
    assert len(queries)==10
    assert data['summary']['total_unique']==size and data['summary']['positive_self']==size
    assert len(data['items'])==30 and 'PRIVATE' not in json.dumps(data)
    print(f'Wiki projection rows={size} select_queries={len(queries)} elapsed={elapsed:.4f}s')
