"""Read existing learning facts in batches; never manufacture mastery or passes."""
import json
from collections import Counter, defaultdict
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

from app.learning.review import _passes_qualify

BUCKETS = ('unseen', 'reinforce', 'positive_self', 'positive_assessed', 'pending', 'uncertain')
GROUPS = {'all': frozenset(BUCKETS), 'unseen': {'unseen'}, 'reinforce': {'reinforce'},
          'positive': {'positive_self','positive_assessed'}, 'pending': {'pending','uncertain'}}
PAGE_SIZE = 30


@contextmanager
def _snapshot(connection):
    own = not connection.in_transaction
    if own:
        connection.execute('BEGIN')
    try:
        yield
    finally:
        if own:
            connection.rollback()


def _utc(value):
    try:
        result = datetime.fromisoformat(value)
        return (result if result.tzinfo else result.replace(tzinfo=UTC)).astimezone(UTC)
    except (ValueError, TypeError):
        return None


def _latest(target, key, row, time_key, rowid_key):
    instant = _utc(row[time_key])
    if instant is None:
        return False
    order = (instant,row[rowid_key])
    if key not in target or order > target[key][0]:
        target[key] = (order,row)
    return True


def _instant(now):
    result = now or datetime.now(UTC)
    if result.tzinfo is None:
        raise ValueError('证据投影时间须含时区')
    return result.astimezone(UTC)


def _material(row):
    source = row['source_status']
    material = row['material_status']
    eligible = bool(row['basis_id'] and source == 'active' and material in {'complete','verified','text_complete'}
                    and (row['source_kind'] == 'feishu' or row['has_reference']))
    label = ('题目依据需核对' if not row['basis_id'] else
             '来源待核对，历史保留' if source == 'missing_pending' else
             '来源已移除，历史保留' if source == 'source_deleted' else
             '来源状态需核对' if source != 'active' else
             '材料不完整' if material not in {'complete','verified','text_complete'} else
             '派生题待补参考' if row['source_kind']=='derived' and not row['has_reference'] else '已保存可练材料')
    return {'source_status':source,'material_status':material,'practice_eligible':eligible,
            'label':label,'saved_state_only':True}


def _review(row, rounds, passes):
    current = [value for value in rounds if value['review_basis_id'] == row['basis_id']]
    active = [value for value in current if value['status'] == 'active']
    selected = max(active or current, key=lambda value: (_utc(value['started_at']) or datetime.min.replace(tzinfo=UTC),
                                                        value['round_rowid']), default=None)
    old_active = next((value for value in rounds if value['status']=='active' and value['review_basis_id']!=row['basis_id']),None)
    saved_passes = passes.get(selected['id'],[]) if selected else []
    dates = sorted({value['activity_date'] for value in saved_passes})
    qualified = bool(selected and selected['status']!='active' and selected['end_reason']=='criteria_met'
                     and _passes_qualify(saved_passes))
    if not row['basis_id']:
        state,label = 'needs_check','依据需核对'
    elif selected and selected['status']=='active':
        state,label = 'active',f'复习中 · {len(dates)}个有效日期'
    elif qualified:
        state,label = 'criteria_met','本轮达标'
    elif selected and selected['end_reason']=='criteria_met':
        state,label = 'needs_check','通过事实需核对'
    elif old_active:
        state,label = 'old_basis_active','旧依据仍在复习'
    else:
        state,label = 'not_joined','未加入当前依据复习'
    return {'state':state,'label':label,'round_id':selected['id'] if selected else None,
            'started_at':selected['started_at'] if selected else None,
            'basis_id':row['basis_id'],'valid_date_count':len(dates),'valid_dates':dates,
            'old_basis_active':bool(old_active),'old_round_id':old_active['id'] if old_active else None,
            'criteria_met':qualified}


def _main(row, attempt, mastery, review, interview, old_evidence, has_exposure, invalid_time):
    if mastery and (not attempt or _utc(mastery['created_at']) >= _utc(attempt['submitted_at'])):
        return 'reinforce','本人后来标记需巩固','independent_mastery',mastery['created_at']
    if attempt:
        if row['question_type']=='theory' and attempt['answer_is_null'] and attempt['explicit_mastery']:
            return 'reinforce','明确不会','explicit_unable',attempt['submitted_at']
        if row['question_type']=='code' and attempt['code_self_result']=='cannot_solve':
            return 'reinforce','自评不会做','code_self',attempt['submitted_at']
        verdict = attempt['verdict'] if attempt['evaluation_status']=='complete' else None
        if verdict=='needs_review':
            return 'reinforce','评价需复习','adopted_evaluation',attempt['submitted_at']
        if row['question_type']=='code' and attempt['code_self_result']=='can_solve':
            return 'positive_self','自评会做','code_self',attempt['submitted_at']
        if row['question_type']=='theory' and verdict=='aligned':
            return 'positive_assessed','本人评价通过' if attempt['corrected_by_user'] else '模型评价通过（已采用）','adopted_evaluation',attempt['submitted_at']
        if verdict=='unable_to_assess':
            return 'uncertain','依据不足，待核对参考','adopted_evaluation',attempt['submitted_at']
        return 'pending','已作答，待评价','submitted_attempt',attempt['submitted_at']
    if invalid_time:
        return 'pending','学习记录时间需核对','invalid_time',None
    if review['state']=='active':
        return 'reinforce','已加入复习，待验证','review_membership',review['started_at']
    if interview:
        return 'pending','已练习，待判断','interview_dialogue',interview['created_at']
    if old_evidence:
        return 'unseen','新版待验证，旧依据证据保留','old_basis',None
    if has_exposure:
        return 'unseen','曾看过相关资料，待独立作答','exposure_only',None
    return 'unseen','尚无本地作答记录','no_evidence',None


def project_questions(connection, question_ids, *, now=None):
    instant = _instant(now)
    with _snapshot(connection):
        return _project(connection,sorted(set(question_ids)),instant.astimezone(UTC))


def _project(connection, ids, now):
    if not ids:
        return {}
    encoded = json.dumps(ids)
    selected = '(SELECT value FROM json_each(?))'
    questions = {row['question_id']:dict(row) for row in connection.execute(
        'SELECT q.id question_id,q.current_version_id,q.question_type,q.source_kind,q.source_status,'
        'v.prompt,v.category_path,v.material_status,b.id basis_id,'
        "CASE WHEN NULLIF(TRIM(v.reference_text),'') IS NOT NULL THEN 1 ELSE 0 END has_reference "
        'FROM question q LEFT JOIN question_version v ON v.id=q.current_version_id AND v.question_id=q.id '
        'LEFT JOIN review_basis b ON b.id=v.review_basis_id AND b.question_id=q.id '
        f'WHERE q.id IN {selected}',(encoded,))}
    latest, independent, linked_mastery, dialogue, jobs = {},{},{},{},{}
    old_evidence, invalid_time = set(),set()
    for value in connection.execute(
        'SELECT t.question_id,a.id attempt_id,a.rowid attempt_rowid,a.task_id,a.question_version_id,'
        'a.submitted_at,a.code_self_result,a.answer_text IS NULL answer_is_null,v.review_basis_id,'
        'e.id evaluation_id,e.status evaluation_status,e.verdict,e.corrected_by_user,'
        'EXISTS(SELECT 1 FROM mastery_assessment m WHERE m.attempt_id=a.id AND m.question_id=t.question_id '
        'AND m.review_basis_id=v.review_basis_id) explicit_mastery '
        'FROM attempt a JOIN task t ON t.id=a.task_id '
        'JOIN question_version v ON v.id=a.question_version_id AND v.question_id=t.question_id '
        'LEFT JOIN evaluation e ON e.attempt_id=a.id AND e.adopted=1 '
        f'WHERE a.submitted_at IS NOT NULL AND t.question_id IN {selected}',(encoded,)):
        row = dict(value)
        question = questions[row['question_id']]
        if row['review_basis_id'] != question['basis_id']:
            old_evidence.add(row['question_id'])
        elif not _latest(latest,row['question_id'],row,'submitted_at','attempt_rowid'):
            invalid_time.add(row['question_id'])
    for value in connection.execute('SELECT m.*,m.rowid mastery_rowid FROM mastery_assessment m '
                                     f'WHERE m.question_id IN {selected}',(encoded,)):
        row = dict(value)
        if row['review_basis_id'] != questions[row['question_id']]['basis_id']:
            old_evidence.add(row['question_id'])
        elif row['attempt_id'] is None:
            _latest(independent,row['question_id'],row,'created_at','mastery_rowid')
        else:
            _latest(linked_mastery,row['attempt_id'],row,'created_at','mastery_rowid')
    rounds = defaultdict(list)
    for value in connection.execute('SELECT r.*,r.rowid round_rowid FROM review_round r '
                                     f'WHERE r.question_id IN {selected}',(encoded,)):
        row = dict(value)
        rounds[row['question_id']].append(row)
        if row['review_basis_id'] != questions[row['question_id']]['basis_id']:
            old_evidence.add(row['question_id'])
    passes = defaultdict(list)
    for value in connection.execute('SELECT p.review_round_id,p.activity_date,p.submitted_at FROM valid_review_pass p '
                                     'JOIN review_round r ON r.id=p.review_round_id '
                                     f'WHERE r.question_id IN {selected}',(encoded,)):
        parsed = _utc(value['submitted_at'])
        if parsed:
            passes[value['review_round_id']].append({'activity_date':value['activity_date'],'submitted_at':parsed.isoformat()})
    for values in passes.values():
        values.sort(key=lambda value:_utc(value['submitted_at']))
    for value in connection.execute('SELECT t.question_id,s.id session_id,s.question_version_id,v.review_basis_id,'
                                     'it.id turn_id,it.rowid turn_rowid,it.created_at FROM interview_session s '
                                     'JOIN task t ON t.id=s.task_id JOIN question_version v ON v.id=s.question_version_id '
                                     "JOIN interview_turn it ON it.session_id=s.id AND it.role='user' "
                                     f'WHERE t.question_id IN {selected}',(encoded,)):
        row = dict(value)
        if row['review_basis_id'] != questions[row['question_id']]['basis_id']:
            old_evidence.add(row['question_id'])
        if row['question_version_id'] == questions[row['question_id']]['current_version_id']:
            _latest(dialogue,row['question_id'],row,'created_at','turn_rowid')
    exposure, future = {},Counter()
    for value in connection.execute('WITH events AS ('
        'SELECT question_id,happened_at FROM question_exposure UNION ALL '
        'SELECT t.question_id,a.answer_exposed_at FROM attempt a JOIN task t ON t.id=a.task_id WHERE a.answer_exposed_at IS NOT NULL '
        'UNION ALL SELECT t.question_id,e.happened_at FROM answer_exposure e '
        'JOIN attempt a ON a.id=e.attempt_id JOIN task t ON t.id=a.task_id) '
        f'SELECT * FROM events WHERE question_id IN {selected}',(encoded,)):
        parsed = _utc(value['happened_at'])
        if parsed and parsed > now:
            future[value['question_id']] += 1
        elif parsed and (value['question_id'] not in exposure or parsed > exposure[value['question_id']]):
            exposure[value['question_id']] = parsed
    for value in connection.execute('SELECT t.question_id,j.id job_id,j.status,j.created_at,j.rowid job_rowid,'
                                     'target.attempt_id FROM model_job j JOIN evaluation_job_target target ON target.job_id=j.id '
                                     'JOIN attempt a ON a.id=target.attempt_id JOIN task t ON t.id=a.task_id '
                                     f'WHERE t.question_id IN {selected}',(encoded,)):
        row = dict(value)
        _latest(jobs,row['attempt_id'],row,'created_at','job_rowid')
    result = {}
    for question_id,row in questions.items():
        attempt = latest.get(question_id,(None,None))[1]
        mastery = independent.get(question_id,(None,None))[1]
        interview = dialogue.get(question_id,(None,None))[1]
        review = _review(row,rounds[question_id],passes)
        at = exposure.get(question_id)
        bucket,label,kind,evidence_at = _main(row,attempt,mastery,review,interview,question_id in old_evidence,
                                             at is not None,question_id in invalid_time)
        relevant_mastery = (mastery if kind=='independent_mastery' else
                            linked_mastery.get(attempt['attempt_id'],(None,None))[1]
                            if attempt and kind in {'explicit_unable','code_self'} else None)
        relevant_attempt = attempt if kind in {'explicit_unable','code_self','adopted_evaluation','submitted_attempt'} else None
        job = jobs.get(attempt['attempt_id'],(None,None))[1] if attempt else None
        result[question_id] = {key:value for key,value in row.items() if key!='has_reference'}
        result[question_id].update(bucket=bucket,label=label,
            evidence={'kind':kind,'at':evidence_at,
                      'attempt_id':relevant_attempt['attempt_id'] if relevant_attempt else None,
                      'evaluation_id':relevant_attempt['evaluation_id'] if relevant_attempt else None,
                      'mastery_id':relevant_mastery['id'] if relevant_mastery else None,
                      'mastery_level':relevant_mastery['level'] if relevant_mastery else None,
                      'session_id':interview['session_id'] if kind=='interview_dialogue' else None,
                      'record_url':f'/questions/{question_id}/history'},
            old_basis_evidence=question_id in old_evidence,review=review,material=_material(row),
            evaluation_job={'id':job['job_id'],'status':job['status']} if job else None,
            exposure={'has_history':at is not None,'last_at':at.isoformat() if at else None,
                      'protected_until':(at+timedelta(hours=24)).isoformat() if at else None,
                      'recent':bool(at and now < at+timedelta(hours=24)),'future_ignored':future[question_id]})
    return result


def summarize(records):
    rows = list(records)
    counts = Counter(row['bucket'] for row in rows)
    return {'total_unique':len(rows),**{bucket:counts[bucket] for bucket in BUCKETS},
            'review_active':sum(row['review']['state']=='active' for row in rows),
            'review_criteria_met':sum(row['review']['criteria_met'] for row in rows),
            'old_basis_review_active':sum(row['review']['old_basis_active'] for row in rows),
            'material_unavailable':sum(not row['material']['practice_eligible'] for row in rows),
            'recent_exposure':sum(row['exposure']['recent'] for row in rows)}


def _topic_sets(connection, topic_ids):
    topics = {row['id']:dict(row) for row in connection.execute('SELECT id,parent_id,title,archived,version FROM wiki_topic')}
    children = defaultdict(list)
    for row in topics.values():
        children[row['parent_id']].append(row['id'])
    wanted = {}
    for topic_id in topic_ids:
        if topic_id is not None and topic_id not in topics:
            raise ValueError('主题不存在')
        pending, descendants = ([topic_id] if topic_id else list(topics)),set()
        while pending:
            current = pending.pop()
            if current not in descendants:
                descendants.add(current)
                pending.extend(children[current])
        wanted[topic_id] = descendants
    links = [tuple(row) for row in connection.execute('SELECT topic_id,question_id FROM wiki_topic_question WHERE active=1')]
    return {topic_id:{question_id for owner,question_id in links if owner in descendants}
            for topic_id,descendants in wanted.items()}


def topic_summaries(connection, topic_ids, *, now=None):
    instant = _instant(now)
    with _snapshot(connection):
        sets = _topic_sets(connection,topic_ids)
        ids = set().union(*sets.values()) if sets else set()
        records = _project(connection,sorted(ids),instant.astimezone(UTC))
        return {topic_id:summarize(records[value] for value in values if value in records)
                for topic_id,values in sets.items()}


def wiki_evidence(connection, topic_id=None, *, now=None, group='all', term='', page=1):
    if group not in GROUPS or type(page) is not int or page<1 or not isinstance(term,str) or len(term)>200:
        raise ValueError('证据筛选无效')
    instant = _instant(now)
    with _snapshot(connection):
        ids = _topic_sets(connection,[topic_id])[topic_id]
        records = _project(connection,sorted(ids),instant.astimezone(UTC))
        needle = term.strip().casefold()
        filtered = [row for row in records.values() if row['bucket'] in GROUPS[group]
                    and (not needle or needle in (row['prompt'] or '').casefold() or needle in (row['category_path'] or '').casefold())]
        order = {'reinforce':0,'uncertain':1,'pending':2,'unseen':3,'positive_self':4,'positive_assessed':5}
        filtered.sort(key=lambda row:(order[row['bucket']],row['question_id']))
        page_count = max(1,(len(filtered)+PAGE_SIZE-1)//PAGE_SIZE)
        page = min(page,page_count)
        return {'topic_id':topic_id,'summary':summarize(records.values()),'total_filtered':len(filtered),
                'page':page,'page_count':page_count,'group':group,'term':term,
                'items':filtered[(page-1)*PAGE_SIZE:page*PAGE_SIZE]}
