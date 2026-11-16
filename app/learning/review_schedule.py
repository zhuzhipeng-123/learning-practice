"""Deterministic FSRS projections from frozen policy and saved learning evidence."""

import hashlib
import json
from collections import defaultdict
from datetime import UTC, datetime, timedelta

from fsrs import Card, Rating, Scheduler

from app.config import local_timezone
from app.learning.review import (
    exposure_times,
    independent_pass_eligible,
    independent_pass_facts,
    review_instant,
)

ALGORITHM = 'fsrs-6.3.2'
POLICY = {'version': 2, 'successes': 3, 'final_gap_days': 7, 'maintenance_interval_days': 30}


def create_policy(connection, round_id, at, *, defer=False):
    """Caller owns the learning transaction. No grade is invented at admission."""
    if not connection.execute("SELECT 1 FROM sqlite_master WHERE name='review_schedule_policy'").fetchone():
        return  # Historical migration steps precede the policy table.
    if connection.execute('SELECT 1 FROM review_schedule_policy WHERE review_round_id=?', (round_id,)).fetchone():
        return
    at = at.astimezone(UTC)
    scheduler = Scheduler(learning_steps=(), relearning_steps=(), maximum_interval=90, enable_fuzzing=False)
    card = Card(card_id=int(hashlib.sha256(round_id.encode()).hexdigest()[:15], 16),
                due=at + timedelta(days=1) if defer else at)
    connection.execute('INSERT INTO review_schedule_policy VALUES (?,?,?,?,?,?)',
        (round_id, ALGORITHM, at.isoformat(), json.dumps(scheduler.to_dict()),
         json.dumps(card.to_dict()), json.dumps(POLICY)))


def initialize_existing_policies(connection, at):
    """Activate forward-only policy for active rounds; retain every historical row."""
    for row in connection.execute("SELECT id FROM review_round WHERE status='active'").fetchall():
        create_policy(connection, row['id'], at)


def schedule_states(connection, *, now=None, round_ids=None):
    """Read-only, batch all evidence. Corrections replay the original submission order."""
    if not connection.execute("SELECT 1 FROM sqlite_master WHERE name='review_schedule_policy'").fetchone():
        return {}
    now = (now or datetime.now(UTC)).astimezone(UTC)
    rows = connection.execute(
        'SELECT p.*,r.question_id,r.review_basis_id,r.status FROM review_schedule_policy p '
        'JOIN review_round r ON r.id=p.review_round_id' +
        (' WHERE r.id IN (SELECT value FROM json_each(?))' if round_ids is not None else ''),
        (json.dumps(list(round_ids)),) if round_ids is not None else (),
    ).fetchall()
    if not rows:
        return {}
    questions = json.dumps(sorted({row['question_id'] for row in rows}))
    attempts = [dict(row) for row in connection.execute(
        'SELECT a.*,a.rowid sequence,t.question_id,v.review_basis_id,e.status evaluation_status,e.verdict,'
        'EXISTS(SELECT 1 FROM mastery_assessment m WHERE m.attempt_id=a.id) explicit_mastery '
        'FROM attempt a JOIN task t ON t.id=a.task_id JOIN question_version v ON v.id=a.question_version_id '
        'LEFT JOIN evaluation e ON e.attempt_id=a.id AND e.adopted=1 '
        'WHERE a.submitted_at IS NOT NULL AND t.question_id IN (SELECT value FROM json_each(?))', (questions,))]
    by_basis = defaultdict(list)
    for attempt in attempts:
        stamp = review_instant(attempt['submitted_at'])
        if stamp is not None and stamp <= now:
            by_basis[(attempt['question_id'], attempt['review_basis_id'])].append((stamp, attempt['sequence'], attempt))
    facts = independent_pass_facts(connection, attempts)
    exposures = exposure_times(connection, [row['question_id'] for row in rows])
    return {row['review_round_id']: _one(connection, dict(row),
            sorted(by_basis[(row['question_id'], row['review_basis_id'])]),
            exposures.get(row['question_id'], []), facts, now) for row in rows}


def _one(connection, row, attempts, exposures, facts, now):
    activated = review_instant(row['activated_at'])
    scheduler = Scheduler.from_dict(json.loads(row['scheduler_json']))
    card = Card.from_dict(json.loads(row['seed_card_json']))
    policy = json.loads(row['policy_json'])
    streak, counted_dates = [], set()
    phase, graduated_at, latest_state = 'consolidating', None, None
    last_learning = activated
    last_gap = 0
    for stamp, _, attempt in attempts:
        exposure_before = [instant for _, instant in exposures if instant is not None and instant <= stamp]
        gap = (stamp - max([last_learning, *exposure_before])).total_seconds() / 86400
        last_learning = max(last_learning, stamp)
        success = (attempt['code_self_result'] == 'can_solve' or
                   (attempt['evaluation_status'] == 'complete' and attempt['verdict'] == 'aligned'))
        failure = (attempt['code_self_result'] == 'cannot_solve' or attempt['verdict'] == 'needs_review' or
                   (attempt['code_self_result'] is None and attempt['answer_text'] is None and attempt['explicit_mastery']))
        guided = facts[0].get(attempt['id'], {}).get('guided_state')
        if guided is not None:
            success, failure = guided == 'success', guided == 'failure'
        latest_state = guided or ('success' if success else 'failure' if failure else (
            'reference' if attempt['verdict'] == 'unable_to_assess' else 'pending'))
        start = review_instant(attempt['started_at'])
        if (stamp < activated or attempt['review_round_id'] != row['review_round_id']
                or start is None or start < activated):
            continue
        if failure:
            card, _ = scheduler.review_card(card, Rating.Again, review_datetime=stamp)
            streak, phase, graduated_at = [], 'consolidating', None
        elif success and independent_pass_eligible(connection, attempt, facts=facts):
            day = attempt['activity_date']
            if day and day not in counted_dates:
                card, _ = scheduler.review_card(card, Rating.Good, review_datetime=stamp)
                counted_dates.add(day)
                streak.append({'attempt_id': attempt['id'], 'date': day, 'at': stamp.isoformat(), 'gap_days': gap})
                last_gap = gap
                interval = (card.due - stamp).total_seconds() / 86400
                if (len(streak) >= policy['successes'] and gap >= policy['final_gap_days']
                        and interval >= policy['maintenance_interval_days']):
                    phase, graduated_at = 'maintenance', graduated_at or stamp.isoformat()
    real_exposures = [instant for _, instant in exposures if instant is not None and instant <= now]
    exposure_end = max(real_exposures) + timedelta(hours=24) if real_exposures else None
    due = max(card.due, attempts[-1][0] + timedelta(hours=24)) if attempts else card.due
    due = max(due, exposure_end) if exposure_end else due
    today = now.astimezone(local_timezone()).date().isoformat()
    today_pass = today in counted_dates
    blocker = ('pending' if latest_state == 'pending' else 'reference' if latest_state == 'reference' else
               'today_pass' if today_pass else 'exposure' if exposure_end and exposure_end > now else None)
    return {'algorithm': row['algorithm'], 'policy_version': policy['version'],
            'review_round_id': row['review_round_id'], 'question_id': row['question_id'], 'basis_id': row['review_basis_id'],
            'phase': phase, 'graduated_at': graduated_at, 'activated_at': row['activated_at'],
            'due_at': due.isoformat(), 'eligible_now': due <= now and blocker is None and row['status'] == 'active',
            'blocker': blocker, 'streak_count': len(streak), 'required_successes': policy['successes'],
            'latest_result': latest_state,
            'success_dates': [item['date'] for item in streak], 'last_gap_days': last_gap,
            'next_interval_days': (card.due - card.last_review).total_seconds()/86400 if card.last_review else None,
            'card': card.to_dict(), 'today_pass': today_pass}
