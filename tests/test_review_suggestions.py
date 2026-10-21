"""Deterministic round suggestions, independently qualified and read-only."""
import json
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.config import local_timezone
from app.learning.learning_clock import local_date
from app.learning.review import independent_pass_eligible, record_valid_pass
from app.main import app
from app.plugins.review.suggestions import ALGORITHM, INTERVAL_DAYS, review_suggestions
from app.storage.database import connect_database
from tests.test_wiki_classification import publish_paths
from tests.test_wiki_evidence import attempt, context, evaluate, mastery, new_version, review

NOW = datetime(2026, 10, 20, 4, tzinfo=UTC)  # Shanghai noon


def fixture(db, kind='code', *, at=NOW-timedelta(days=12)):
    q = publish_paths(db, ['八股 > 建议测试'], kind=kind)[0]['id']
    r = review(db, q, at)
    return q, r


def answer(db, q, r, at, outcome='can_solve', *, human=False, version=None):
    a = attempt(db, q, at, code=outcome if outcome in {'can_solve','cannot_solve'} else None,
                answer=None if outcome=='explicit_unable' else 'PRIVATE SUGGESTION ANSWER',
                version_id=version, round_id=r)
    if outcome=='explicit_unable':
        mastery(db,q,at,attempt_id=a,level='unknown',version_id=version)
    elif outcome not in {'can_solve','cannot_solve','pending'}:
        evaluate(db,a,outcome,at=at,human=human)
    if outcome in {'can_solve','aligned'}:
        record_valid_pass(db,a,True)
    return a


def one(db, r=None, *, now=NOW):
    rows = review_suggestions(db,now=now)
    return next(row for row in rows if row['review_round_id']==r) if r else rows[0]


def test_manual_membership_due_today_but_first_explicit_failure_due_tomorrow(database):
    q,r=fixture(database,'theory',at=NOW)
    first=one(database)
    assert first['eligible_now'] and first['algorithm']==ALGORITHM and first['valid_date_count']==0
    answer(database,q,r,NOW,'explicit_unable')
    failed=one(database)
    assert failed['suggested_at']=='2026-10-20T16:00:00+00:00'
    assert failed['group']=='upcoming' and not failed['eligible_now']
    assert failed['needs_reinforcement']


@pytest.mark.parametrize('k,interval',list(enumerate(INTERVAL_DAYS,start=1))+[(5,14)])
def test_saved_distinct_dates_control_interval_without_recomputing_dates(database,k,interval):
    q,r=fixture(database,at=NOW-timedelta(days=20))
    latest=NOW-timedelta(days=1)
    version=context(database,q)
    for index in range(k):
        at=latest-timedelta(days=k-1-index)
        a=attempt(database,q,at,code='can_solve',round_id=r)
        # Retained activity_date is authoritative even if it differs from recomputed timezone dates.
        activity=f'2026-10-{index+1:02d}'
        database.execute('INSERT INTO valid_review_pass VALUES (?,?,?,?,?)',(f'pass-{index}',r,a,activity,at.isoformat()))
    row=one(database)
    assert row['valid_date_count']==k
    expected=datetime.combine(local_date(latest)+timedelta(days=interval),datetime.min.time(),
                              tzinfo=local_timezone()).astimezone(UTC)
    assert row['suggested_at']==expected.isoformat()
    assert row['valid_dates']==[f'2026-10-{i+1:02d}' for i in range(k)]
    assert row['basis_id']==version['review_basis_id']


def test_same_day_pass_failure_pass_uses_latest_attempt_not_earliest_daily_pass(database):
    q,r=fixture(database)
    day=NOW-timedelta(days=2)
    early=answer(database,q,r,day,'can_solve')
    answer(database,q,r,day+timedelta(hours=1),'cannot_solve')
    assert one(database)['needs_reinforcement']
    latest=answer(database,q,r,day+timedelta(hours=2),'can_solve')
    row=one(database)
    assert not row['needs_reinforcement'] and row['valid_date_count']==1
    assert database.execute('SELECT attempt_id FROM valid_review_pass').fetchone()[0]==early
    assert latest!=early and row['eligible_now']


@pytest.mark.parametrize('newer_first',[False,True])
def test_utc_microseconds_and_rowid_break_ties_without_evaluation_arrival_order(database,newer_first):
    q,r=fixture(database,'theory')
    older=answer(database,q,r,NOW-timedelta(days=2),'aligned')
    stamp=NOW-timedelta(days=1)
    if newer_first:
        failed=answer(database,q,r,stamp,'needs_review')
        answer(database,q,r,stamp,'aligned')
    else:
        failed=answer(database,q,r,stamp-timedelta(microseconds=1),'needs_review')
        answer(database,q,r,stamp,'aligned')
    evaluate(database,older,'needs_review',at=NOW)  # late result belongs to the old answer
    assert not one(database)['needs_reinforcement']
    assert failed!=older


@pytest.mark.parametrize('outcome,blocker',[('pending','pending'),('unable_to_assess','reference')])
def test_pending_or_insufficient_evidence_never_becomes_failure(database,outcome,blocker):
    q,r=fixture(database,'theory',at=NOW)
    answer(database,q,r,NOW,outcome)
    row=one(database)
    assert not row['needs_reinforcement'] and row['blocker']==blocker
    assert row['group']=='waiting' and not row['eligible_now']


def test_unadopted_result_and_level_only_change_do_not_create_failures(database):
    q,r=fixture(database,'theory',at=NOW)
    a=answer(database,q,r,NOW,'pending')
    evaluate(database,a,'needs_review',adopted=False)
    mastery(database,q,NOW,level='unknown')
    row=one(database)
    assert row['blocker']=='pending' and not row['needs_reinforcement']
    assert row['valid_date_count']==0


@pytest.mark.parametrize('channel',['question','attempt','answer'])
def test_all_exposure_channels_use_exact_24h_and_future_records_are_diagnostic(database,channel):
    q,r=fixture(database)
    a=attempt(database,q,NOW-timedelta(days=2),code='can_solve',round_id=r)
    at=NOW-timedelta(hours=2)
    if channel=='question':
        database.execute('INSERT INTO question_exposure VALUES (?,?)',(q,at.isoformat()))
    elif channel=='attempt':
        database.execute('UPDATE attempt SET answer_exposed_at=? WHERE id=?',(at.isoformat(),a))
    else:
        database.execute('INSERT INTO answer_exposure VALUES (?,?)',(a,at.isoformat()))
    database.execute('INSERT INTO question_exposure VALUES (?,?)',(q,(NOW+timedelta(days=90)).isoformat()))
    row=one(database)
    assert row['suggested_at']==(at+timedelta(hours=24)).isoformat()
    assert row['blocker']=='exposure' and row['future_exposure_count']==1
    assert not row['eligible_now']
    boundary=one(database,now=at+timedelta(hours=24))
    assert boundary['eligible_now'] and boundary['blocker'] is None


def test_own_answer_exposure_permanently_disqualifies_that_attempt_in_both_paths(database):
    q,r=fixture(database)
    a=attempt(database,q,NOW-timedelta(days=2),code='can_solve',round_id=r)
    database.execute('UPDATE attempt SET answer_exposed_at=? WHERE id=?',((NOW-timedelta(days=4)).isoformat(),a))
    record_valid_pass(database,a,True)
    saved=database.execute('SELECT * FROM attempt WHERE id=?',(a,)).fetchone()
    assert not independent_pass_eligible(database,saved)
    row=one(database)
    assert row['valid_date_count']==0 and row['eligible_now']
    assert database.execute('SELECT count(*) FROM valid_review_pass').fetchone()[0]==0


def test_unverified_reference_success_requires_shared_human_override(database):
    q,r=fixture(database,'theory')
    v=context(database,q)
    database.execute('INSERT INTO reference_verification VALUES (?,0,?,?)',(v['id'],'fixture',NOW.isoformat()))
    a=answer(database,q,r,NOW-timedelta(days=2),'aligned')
    assert one(database)['valid_date_count']==0
    evaluate(database,a,'aligned',human=True)
    record_valid_pass(database,a,True)
    assert one(database)['valid_date_count']==1


def test_old_frozen_basis_ignores_new_basis_answers_and_uses_its_own_material(database):
    q,r=fixture(database)
    old=context(database,q)
    answer(database,q,r,NOW-timedelta(days=3),'cannot_solve')
    new=new_version(database,q)
    database.execute("UPDATE question_version SET material_status='incomplete' WHERE id=?",(new,))
    answer(database,q,r,NOW-timedelta(days=1),'can_solve',version=new)
    row=one(database)
    assert row['old_basis'] and row['question_version_id']==old['id']
    assert row['basis_id']==old['review_basis_id'] and row['needs_reinforcement']
    assert row['blocker'] is None and row['valid_date_count']==0


def test_revoked_pass_recomputes_and_ended_rounds_are_excluded(database):
    q,r=fixture(database)
    a=answer(database,q,r,NOW-timedelta(days=1),'can_solve')
    assert one(database)['valid_date_count']==1
    record_valid_pass(database,a,False)
    assert one(database)['valid_date_count']==0
    database.execute("UPDATE review_round SET status='ended',ended_at=?,end_reason='criteria_met' WHERE id=?",(NOW.isoformat(),r))
    assert review_suggestions(database,now=NOW)==[]


def test_today_pass_is_separate_from_future_interval_and_does_not_offer_another_day(database):
    q,r=fixture(database)
    answer(database,q,r,NOW,'can_solve')
    row=one(database)
    assert row['blocker']=='today_pass' and row['group']=='today_complete'
    assert row['today_pass'] and not row['eligible_now']


def test_active_draft_and_missing_material_direct_to_existing_resolution(database):
    q,r=fixture(database)
    a=attempt(database,q,NOW,round_id=r,draft=True)
    task=database.execute('SELECT task_id FROM attempt WHERE id=?',(a,)).fetchone()[0]
    database.execute("UPDATE task SET status='in_progress' WHERE id=?",(task,))
    row=one(database)
    assert row['blocker']=='draft' and row['action_url']==f'/practice/{task}'
    database.execute("UPDATE task SET status='retired' WHERE id=?",(task,))
    assert one(database)['blocker'] is None
    database.execute("UPDATE question_version SET material_status='incomplete' WHERE id=?",(context(database,q)['id'],))
    assert one(database)['blocker']=='material'


def test_retired_draft_does_not_hide_its_continuing_interview(database):
    q,r=fixture(database)
    a=attempt(database,q,NOW-timedelta(days=1),round_id=r,draft=True)
    task=database.execute('SELECT task_id FROM attempt WHERE id=?',(a,)).fetchone()[0]
    database.execute("UPDATE task SET status='retired' WHERE id=?",(task,))
    database.execute("INSERT INTO interview_session VALUES (?,?,?,'active',?,NULL)",
                     ('active-session',task,context(database,q)['id'],NOW.isoformat()))
    row=one(database)
    assert row['blocker']=='session' and row['action_url']=='/interview/active-session'


def test_microsecond_exposure_boundary_agrees_with_write_path(database):
    q,r=fixture(database)
    at=NOW-timedelta(hours=24)+timedelta(microseconds=1)
    database.execute('INSERT INTO question_exposure VALUES (?,?)',(q,at.isoformat()))
    a=answer(database,q,r,NOW,'can_solve')
    saved=database.execute('SELECT * FROM attempt WHERE id=?',(a,)).fetchone()
    assert not independent_pass_eligible(database,saved)
    assert one(database)['blocker']=='exposure'
    assert one(database,now=NOW+timedelta(microseconds=1))['eligible_now']


def test_failure_uses_project_timezone_at_date_boundary(database,monkeypatch):
    q,r=fixture(database)
    at=datetime(2026,10,19,18,tzinfo=UTC)  # Oct 20 in Shanghai
    answer(database,q,r,at,'cannot_solve')
    assert one(database)['suggested_at']=='2026-10-20T16:00:00+00:00'
    monkeypatch.setenv('LEARNING_TIMEZONE','UTC')
    assert one(database)['suggested_at']=='2026-10-20T00:00:00+00:00'


def test_nonindependent_success_does_not_leave_an_older_pending_blocker(database):
    q,r=fixture(database,'theory')
    answer(database,q,r,NOW-timedelta(days=3),'pending')
    database.execute('INSERT INTO question_exposure VALUES (?,?)',(q,(NOW-timedelta(days=2,hours=1)).isoformat()))
    answer(database,q,r,NOW-timedelta(days=2),'aligned')
    row=one(database)
    assert row['valid_date_count']==0 and row['blocker'] is None


@pytest.mark.parametrize('size',[20,120])
def test_suggestions_batch_reads_have_fixed_query_budget(database,size):
    questions=publish_paths(database,['八股 > 批量 > '+str(i) for i in range(size)],kind='code')
    for item in questions:
        r=review(database,item['id'],NOW-timedelta(days=4))
        attempt(database,item['id'],NOW-timedelta(days=2),code='can_solve',round_id=r)
    database.commit()
    selects=[]
    database.set_trace_callback(lambda sql: selects.append(sql) if sql.lstrip().upper().startswith('SELECT') else None)
    try:
        rows=review_suggestions(database,now=NOW)
    finally:
        database.set_trace_callback(None)
    assert len(rows)==size and len(selects)==7


def test_service_is_query_only_and_does_not_return_answers_or_create_work(database):
    q,r=fixture(database,'theory')
    answer(database,q,r,NOW-timedelta(days=2),'pending')
    database.commit()
    before=list(database.iterdump())
    database.execute('PRAGMA query_only=ON')
    rows=review_suggestions(database,now=NOW)
    assert 'PRIVATE' not in json.dumps(rows) and 'reference_text' not in json.dumps(rows)
    assert list(database.iterdump())==before
    database.execute('PRAGMA query_only=OFF')


def test_http_suggestion_and_review_get_never_retire_expired_tasks(tmp_path,monkeypatch):
    monkeypatch.setenv('LEARNING_DATA_DIR',str(tmp_path/'http'))
    monkeypatch.setattr('app.plugins.review.pages.local_now',lambda:NOW)
    monkeypatch.setattr('app.plugins.review.api.local_now',lambda:NOW)
    with TestClient(app) as client:
        db=connect_database(app.state.database_path)
        q,r=fixture(db,'theory')
        a=attempt(db,q,NOW-timedelta(days=20),round_id=r,draft=True)
        db.execute("UPDATE task SET origin='daily',status='pending' WHERE id=(SELECT task_id FROM attempt WHERE id=?)",(a,))
        db.commit()
        before=list(db.iterdump())
        response=client.get('/api/review/suggestions')
        assert response.status_code==200 and response.headers['cache-control']=='no-store'
        assert response.json()['items'][0]['review_round_id']==r
        page=client.get('/review?view=suggested')
        assert page.status_code==200 and '本轮建议' in page.text and '现在建议' in page.text
        assert 'PRIVATE' not in page.text
        assert list(db.iterdump())==before
        db.close()
