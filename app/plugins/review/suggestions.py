"""Explain this active round's next practice time from saved learning facts."""
from collections import defaultdict
from datetime import UTC, datetime, time, timedelta

from app.config import local_timezone
from app.learning.learning_clock import local_date
from app.learning.review import (
    exposure_times,
    independent_pass_eligible,
    independent_pass_facts,
    review_instant,
)
from app.learning.review_schedule import schedule_states

ALGORITHM = 'review-suggestion-v1'
INTERVAL_DAYS = (1, 3, 7, 14)


def review_suggestions(connection, *, now):
    if now.tzinfo is None:
        raise ValueError('建议时间须含时区')
    now = now.astimezone(UTC)
    own = not connection.in_transaction
    if own:
        connection.execute('BEGIN')
    try:
        return _suggestions(connection, now)
    finally:
        if own:
            connection.rollback()


def _suggestions(connection, now):
    rounds = connection.execute(
        'SELECT r.*,q.current_version_id,q.source_kind,q.source_status,q.question_type,'
        'v.id question_version_id,v.prompt,v.material_status,v.category_path,'
        "NULLIF(TRIM(v.reference_text),'') IS NOT NULL has_reference,"
        'v.review_basis_id!=(SELECT review_basis_id FROM question_version WHERE id=q.current_version_id) old_basis '
        'FROM review_round r JOIN question q ON q.id=r.question_id JOIN question_version v ON v.id=('
        'SELECT id FROM question_version WHERE question_id=q.id AND review_basis_id=r.review_basis_id '
        "ORDER BY rowid DESC LIMIT 1) WHERE r.status='active'").fetchall()
    if not rounds:
        return []
    attempts = [dict(row) for row in connection.execute(
        'SELECT a.*,a.rowid attempt_rowid,e.verdict,e.status evaluation_status,'
        'EXISTS(SELECT 1 FROM mastery_assessment m WHERE m.attempt_id=a.id) explicit_mastery '
        'FROM attempt a JOIN review_round r ON r.id=a.review_round_id '
        'LEFT JOIN evaluation e ON e.attempt_id=a.id AND e.adopted=1 '
        "WHERE r.status='active' AND a.submitted_at IS NOT NULL")]
    facts = independent_pass_facts(connection, attempts)
    exposures = exposure_times(connection, [row['question_id'] for row in rounds])
    by_round, passes = defaultdict(list), defaultdict(list)
    for attempt in attempts:
        stamp = review_instant(attempt['submitted_at'])
        if stamp and stamp <= now:
            by_round[attempt['review_round_id']].append((stamp, attempt['attempt_rowid'], attempt))
    for row in connection.execute('SELECT p.* FROM valid_review_pass p JOIN review_round r ON r.id=p.review_round_id '
                                  "WHERE r.status='active'"):
        passes[row['review_round_id']].append(dict(row))
    conflicts = defaultdict(list)
    for row in connection.execute(
        'SELECT t.question_id,t.id task_id,t.status task_status,t.origin,p.plan_date,s.id session_id,a.id draft_id FROM task t '
        'JOIN daily_plan p ON p.id=t.plan_id LEFT JOIN interview_session s ON s.task_id=t.id AND s.status=\'active\' '
        'LEFT JOIN attempt a ON a.task_id=t.id AND a.submitted_at IS NULL '
        "WHERE s.id IS NOT NULL OR (a.id IS NOT NULL AND t.status IN ('pending','in_progress') "
        "AND p.plan_date<=?)", (local_date(now).isoformat(),)):
        item = dict(row)
        if item['task_status'] not in {'pending','in_progress'} or item['plan_date']>local_date(now).isoformat():
            item['draft_id'] = None
        conflicts[row['question_id']].append(item)
    schedules = schedule_states(connection, now=now, round_ids=[row['id'] for row in rounds])
    result = [_one(connection, dict(row), by_round[row['id']], passes[row['id']],
                   exposures.get(row['question_id'], []), conflicts[row['question_id']], facts, now,
                   schedules.get(row['id'])) for row in rounds]
    ranks = {'due':0, 'later_today':1, 'waiting':2, 'today_complete':3, 'upcoming':4}
    return sorted(result, key=lambda row: (ranks[row['group']], not row['needs_reinforcement'],
                                          row['suggested_at'], row['review_round_id']))


def _one(connection, row, attempts, passes, exposures, conflicts, facts, now, schedule=None):
    attempts.sort(key=lambda item: (item[0], item[1]))
    latest_success = latest_failure = latest_pending = None
    latest_state = decisive_state = None
    for stamp, _, attempt in attempts:
        fact = facts[0].get(attempt['id'])
        if not fact or fact['review_basis_id'] != row['review_basis_id']:
            continue
        success = (attempt['code_self_result']=='can_solve' or
                   (attempt['evaluation_status']=='complete' and attempt['verdict']=='aligned'))
        failure = (attempt['code_self_result']=='cannot_solve' or
                   (attempt['code_self_result'] is None and attempt['answer_text'] is None and attempt['explicit_mastery']) or
                   (attempt['evaluation_status']=='complete' and attempt['verdict']=='needs_review'))
        guided = fact.get('guided_state')
        if guided is not None:
            success, failure = guided == 'success', guided == 'failure'
        if success and independent_pass_eligible(connection, attempt, facts=facts):
            latest_success = stamp
            latest_state = decisive_state = 'success'
        elif failure:
            latest_failure = stamp
            latest_state = decisive_state = 'failure'
        elif success:
            latest_state = 'nonindependent_success'
        elif guided == 'partial':
            latest_state = 'partial'
        else:
            latest_pending = stamp
            latest_state = guided or ('reference' if attempt['verdict']=='unable_to_assess' else 'pending')
    valid = [stamp for item in passes if (stamp:=review_instant(item['submitted_at'])) is not None and stamp <= now]
    dates = {item['activity_date'] for item in passes if review_instant(item['submitted_at']) in valid}
    k = len(dates)
    started = review_instant(row['started_at'])
    anchor = max(valid + ([latest_success] if latest_success else []), default=None)
    # Submission order, including rowid ties, determines whether the last decisive result failed.
    failure_last = decisive_state=='failure'
    if failure_last:
        suggested_day = local_date(latest_failure) + timedelta(days=1)
        reason = '最近一次明确不会或评价需复习，建议从提交次日再练。'
    elif k and anchor:
        interval = INTERVAL_DAYS[min(k-1, len(INTERVAL_DAYS)-1)]
        suggested_day = local_date(anchor) + timedelta(days=interval)
        reason = f'本轮已有{k}个有效日期，最近独立成功后间隔{interval}天。'
    else:
        suggested_day = local_date(started or now)
        reason = '本轮尚无有效独立通过，从入轮当天开始。'
    suggested = datetime.combine(suggested_day, time.min, tzinfo=local_timezone()).astimezone(UTC)
    real_exposures = [stamp for _, stamp in exposures if stamp is not None and stamp <= now]
    future = sum(stamp is None or stamp > now for _, stamp in exposures)
    exposure_end = max(real_exposures) + timedelta(hours=24) if real_exposures else None
    if exposure_end:
        suggested = max(suggested, exposure_end)
    today_pass = local_date(now).isoformat() in dates
    if schedule:
        suggested = review_instant(schedule['due_at'])
        today_pass = schedule['today_pass']
        reason = ('已毕业，按低频维护日期安排。' if schedule['phase'] == 'maintenance' else
                  f"巩固中，当前连续{schedule['streak_count']}个独立通过日期；按本次表现安排下次复习。")
    blocker = None
    action_url = None
    label = ''
    if conflicts:
        conflict = next((item for item in conflicts if item['draft_id']), conflicts[0])
        blocker = 'draft' if conflict['draft_id'] else 'session'
        label = '先继续已有的未提交练习。' if blocker=='draft' else '先继续已打开的面试。'
        action_url = f"/practice/{conflict['task_id']}" if blocker=='draft' else f"/interview/{conflict['session_id']}"
    elif row['source_status']!='active' or row['material_status'] not in {'complete','verified','text_complete'} or (
            row['source_kind']=='derived' and not row['has_reference']):
        blocker, label = 'material', '材料暂不可练，请核对本轮依据与参考。'
        action_url = f"/questions/{row['question_id']}/history"
    elif ((schedule and schedule['blocker'] in {'pending', 'reference'}) or
          (not schedule and latest_state in {'pending', 'reference'} and latest_pending is not None)):
        blocker = schedule['blocker'] if schedule else latest_state
        label = '最新作答等待采用评价。' if blocker=='pending' else '最新评价依据不足，请核对参考。'
        action_url = f"/questions/{row['question_id']}/history"
    elif today_pass:
        blocker, label = 'today_pass', '本日已有有效通过，继续普通练习不会再增加一天。'
    elif exposure_end and exposure_end > now:
        blocker, label = 'exposure', '已看过参考或含答案记录，独立作答须等到提示时刻。'
    eligible = suggested <= now and blocker is None
    group = ('due' if eligible else 'waiting' if blocker in {'material','draft','session','pending','reference'} else
             'today_complete' if today_pass else 'later_today' if local_date(suggested)==local_date(now) else 'upcoming')
    row.update(algorithm=ALGORITHM, review_round_id=row['id'], basis_id=row['review_basis_id'],
               suggested_at=suggested.isoformat(), suggested_label=suggested.astimezone(local_timezone()).strftime('%Y-%m-%d %H:%M'),
               reason=reason, eligible_now=eligible, blocker=blocker, blocker_label=label, action_url=action_url,
               group=group, valid_date_count=k, valid_dates=sorted(dates), needs_reinforcement=failure_last,
               future_exposure_count=future, today_pass=today_pass)
    if schedule:
        row.update({key: schedule[key] for key in ('phase', 'streak_count', 'required_successes',
            'last_gap_days', 'next_interval_days', 'activated_at', 'graduated_at', 'policy_version', 'algorithm')})
        row['historical_valid_date_count'] = k
        row['valid_date_count'] = schedule['streak_count']
        row['valid_dates'] = schedule['success_dates']
        row['needs_reinforcement'] = failure_last if schedule['latest_result'] == 'partial' else schedule['latest_result'] == 'failure'
    return row
