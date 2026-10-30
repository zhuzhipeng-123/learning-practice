"""Resident projections of unfinished, explicitly allocated practice batches."""

import json

from app.learning.learning_clock import local_today


def pending_batches(connection, *, origin=None, question_type=None, exclude_ids=()):
    """Read metadata only; never publish pending generation or adopt legacy auto draws."""
    tasks = connection.execute(
        "SELECT t.*,p.plan_date,v.prompt,v.category_path,q.question_type,EXISTS "
        "(SELECT 1 FROM question_derivation d WHERE d.question_id=q.id) is_variant, "
        "EXISTS(SELECT 1 FROM reference_correction c WHERE c.version_id=t.question_version_id) has_correction, "
        "(SELECT s.id FROM interview_session s WHERE s.task_id=t.id AND s.status='active' "
        "AND NOT EXISTS(SELECT 1 FROM attempt a WHERE a.task_id=t.id AND a.submitted_at IS NULL) "
        "ORDER BY s.rowid DESC LIMIT 1) session_id "
        "FROM task t JOIN daily_plan p ON p.id=t.plan_id JOIN question q ON q.id=t.question_id "
        "JOIN question_version v ON v.id=t.question_version_id "
        "WHERE t.origin IN ('daily','free_practice') AND t.status IN ('pending','in_progress') "
        "AND p.plan_date<=? ORDER BY t.status='in_progress' DESC,COALESCE(t.started_at,t.created_at),t.id",
        (local_today().isoformat(),),
    ).fetchall()
    excluded = set(exclude_ids)
    tasks = [dict(task) for task in tasks if task['id'] not in excluded
             and (origin is None or task['origin'] == origin)
             and (question_type is None or task['question_type'] == question_type)]
    if not tasks:
        return []
    plans = json.dumps(sorted({task['plan_id'] for task in tasks}))
    task_ids = json.dumps([task['id'] for task in tasks])
    allocations = {}
    published_free = {row['id'] for row in connection.execute(
        "SELECT b.id FROM free_practice_batch b JOIN idempotency_record r "
        "ON r.request_key='free-confirmed:' || b.id AND r.operation='free_batch_confirmation' "
        "WHERE b.status='complete' AND b.result_json IS NOT NULL "
        "AND b.plan_id IN (SELECT value FROM json_each(?))", (plans,))}
    for row in connection.execute(
        "SELECT request_key,operation,result_json FROM idempotency_record "
        "WHERE operation IN ('daily_batch','create_daily_plan','daily_context_snapshot','free_practice','practice_variants','practice_recover') "
        "AND (json_extract(result_json,'$.plan_id') IN (SELECT value FROM json_each(?)) "
        "OR EXISTS(SELECT 1 FROM json_each(result_json,'$.task_ids') ids "
        "WHERE ids.value IN (SELECT value FROM json_each(?)))) ORDER BY rowid", (plans, task_ids),
    ):
        result = json.loads(row['result_json'])
        ids = result.get('task_ids', [task['id'] for task in result.get('tasks', [])])
        if row['operation'] == 'daily_context_snapshot':
            ids = list(result.get('daily_contexts', {}))
        key = row['request_key']
        visible = True
        if row['operation'] in {'free_practice', 'practice_variants'} and key.startswith('free-batch:'):
            visible = key.removeprefix('free-batch:') in published_free
        for task_id in ids:
            if row['operation'] == 'practice_recover' and task_id in allocations:
                allocations[task_id]['visible'] = True
            else:
                allocations[task_id] = {'key': key, 'visible': visible, 'task_ids': ids}
    batches = {}
    for task in tasks:
        allocation = allocations.get(task['id'])
        if allocation and not allocation['visible']:
            continue
        key = task['origin'] + ':' + (allocation['key'] if allocation else task['plan_id'])
        batch = batches.setdefault(key, {'key': key, 'plan_date': task['plan_date'],
            'origin': task['origin'], 'unconfirmed': bool(allocation and allocation['key'].startswith('daily-auto:')),
            'member_ids': allocation['task_ids'] if allocation else [], 'tasks': []})
        batch['tasks'].append(task)
        if allocation is None:
            batch['member_ids'].append(task['id'])
    members = json.dumps(sorted({task_id for batch in batches.values() for task_id in batch['member_ids']}))
    states = {row['id']: row for row in connection.execute(
        'SELECT t.id,t.status,t.origin,q.question_type FROM task t JOIN question q ON q.id=t.question_id '
        'WHERE t.id IN (SELECT value FROM json_each(?))', (members,))}
    for batch in batches.values():
        original = [states[task_id] for task_id in batch.pop('member_ids') if task_id in states
                    and states[task_id]['origin'] == batch['origin']
                    and (question_type is None or states[task_id]['question_type'] == question_type)]
        batch['original_total'] = len(original)
        batch['completed'] = sum(task['status'] == 'completed' for task in original)
        batch['abandoned'] = sum(task['status'] == 'cancelled' for task in original)
    return list(batches.values())
