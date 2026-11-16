"""Resident metadata and explicit prior-note reading for practice tasks."""
import json
from datetime import UTC, datetime

from app.learning.exposure import expose_questions
from app.learning.review import review_instant
from app.storage.transactions import atomic


def daily_contexts(connection, tasks, *, use_receipts=True, include_other_origins=False):
    tasks = [task for task in tasks if include_other_origins or task['origin'] == 'daily']
    if not tasks:
        return {}
    ids = json.dumps(sorted({task['question_id'] for task in tasks}))
    first = dict(connection.execute('SELECT id,first_submitted_at FROM question '
        'WHERE id IN (SELECT value FROM json_each(?))', (ids,)))
    attempts = {}
    for row in connection.execute(
        'SELECT a.id,a.rowid sequence,a.task_id,t.question_id,a.question_version_id,a.submitted_at,'
        'a.activity_date,(length(trim(COALESCE(a.note,\'\')))>0) has_note '
        'FROM attempt a JOIN task t ON t.id=a.task_id WHERE a.submitted_at IS NOT NULL '
        'AND t.question_id IN (SELECT value FROM json_each(?))', (ids,)):
        attempts.setdefault(row['question_id'], []).append(dict(row))
    frozen = {}
    if use_receipts:
        for row in connection.execute(
            "SELECT result_json FROM idempotency_record WHERE operation IN ('daily_batch','create_daily_plan','daily_context_snapshot') "
            "AND json_extract(result_json,'$.plan_id') IN (SELECT value FROM json_each(?)) ORDER BY rowid",
            (json.dumps(sorted({task['plan_id'] for task in tasks})),)):
            frozen.update(json.loads(row[0]).get('daily_contexts', {}))
    result = {}
    for task in tasks:
        cutoff = review_instant(task['created_at'])
        history = attempts.get(task['question_id'], [])
        previous = [row for row in history if row['task_id'] != task['id'] and
            (instant := review_instant(row['submitted_at'])) is not None and cutoff is not None and instant <= cutoff]
        prior = max(previous, key=lambda row: (review_instant(row['submitted_at']), row['sequence']), default=None)
        first_time = review_instant(first.get(task['question_id']))
        invalid_history = any(row['task_id'] != task['id'] and review_instant(row['submitted_at']) is None for row in history)
        note_unavailable = invalid_history or cutoff is None
        kind = 'old' if prior or (first_time is not None and cutoff is not None and first_time < cutoff) else 'new'
        if not use_receipts and (first.get(task['question_id']) is not None or history):
            kind = 'old'
        if cutoff is None or (kind == 'new' and (invalid_history or
                (first.get(task['question_id']) is not None and first_time is None))):
            kind = 'unavailable'
        snapshot = frozen.get(task['id'])
        if snapshot:
            kind = snapshot['kind']
            prior = next((row for row in previous if row['id'] == snapshot.get('previous_attempt_id')), None)
            note_unavailable = snapshot.get('note_unavailable', False) or bool(snapshot.get('previous_attempt_id') and prior is None)
        result[task['id']] = {'kind': kind, 'previous_attempt_id': prior['id'] if prior else None,
            'has_note': bool(prior and prior['has_note'] and not note_unavailable), 'note_unavailable': note_unavailable,
            'activity_date': prior['activity_date'] if prior else None,
            'version_changed': bool(prior and prior['question_version_id'] != task['question_version_id'])}
        if snapshot and snapshot.get('selection_policy'):
            result[task['id']].update({key: snapshot[key] for key in ('selection_policy', 'review_round_id') if key in snapshot})
    return result


def freeze_daily_contexts(connection, task_ids, *, selected=None):
    tasks = connection.execute('SELECT * FROM task WHERE id IN (SELECT value FROM json_each(?))',
                               (json.dumps(task_ids),)).fetchall()
    contexts = daily_contexts(connection, tasks, use_receipts=selected is not None)
    if selected is not None:
        choices = {row['id']: row for row in selected}
        for task in tasks:
            row = choices.get(task['question_id'])
            if row is None:
                continue
            contexts[task['id']].update(kind='new' if row['is_new'] else 'old', selection_policy='due-review-v2',
                                        review_round_id=row.get('review_round_id'))
    return contexts


def composition(contexts, old_percent=40):
    fresh = sum(value['kind'] == 'new' for value in contexts.values())
    total = len(contexts)
    return {'new': fresh, 'old': sum(value['kind'] == 'old' for value in contexts.values()),
            'unavailable': sum(value['kind'] == 'unavailable' for value in contexts.values()),
            'target_new': total - (total * old_percent + 50) // 100}


@atomic
def read_previous_note(connection, task_id):
    task = connection.execute('SELECT * FROM task WHERE id=?', (task_id,)).fetchone()
    context = daily_contexts(connection, [task] if task else [], include_other_origins=True).get(task_id)
    if not context or context['kind'] != 'old':
        raise ValueError('本次任务没有旧题备注')
    if context['note_unavailable']:
        raise ValueError('上次备注来源时间不可核对，请查看历次记录')
    note = None
    if context['previous_attempt_id']:
        note = connection.execute('SELECT note FROM attempt WHERE id=?', (context['previous_attempt_id'],)).fetchone()[0]
    exposed = bool(note and note.strip())
    if exposed:
        expose_questions(connection, [task['question_id']], datetime.now(UTC).isoformat())
    return {**context, 'note': note if exposed else None, 'exposed': exposed}
