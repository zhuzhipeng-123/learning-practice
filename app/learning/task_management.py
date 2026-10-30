from datetime import UTC, datetime

from app.core.idempotency import IdempotencyConflictError, _load_idempotent, _save_idempotent
from app.learning.lifecycle import retire_tasks
from app.storage.transactions import atomic


@atomic
def cancel_unstarted_task(connection, task_id):
    task = connection.execute('SELECT status,cancelled_at FROM task WHERE id=?', (task_id,)).fetchone()
    if not task:
        raise ValueError('任务不存在')
    if task['status'] == 'cancelled':
        return {'status': 'cancelled'}
    if task['cancelled_at']:
        raise ValueError('这题已经找回过，请刷新页面后使用“放弃这题”重新确认；本次没有取消')
    if task['status'] != 'pending' or connection.execute(
        'SELECT 1 FROM attempt WHERE task_id=? UNION ALL SELECT 1 FROM interview_session WHERE task_id=?',
        (task_id, task_id),
    ).fetchone():
        raise ValueError('这题已经开始或有面试记录，请继续完成，不能取消')
    connection.execute("UPDATE task SET status='cancelled',cancelled_at=? WHERE id=?", (datetime.now(UTC).isoformat(), task_id))
    return {'status': 'cancelled'}


@atomic
def abandon_practice(connection, selections, request_key):
    """Cancel the observed unfinished work, without adding any learning evidence."""
    if not request_key or len(request_key) > 200:
        raise ValueError('请求标识不能为空或超过200字符')
    payload = {'tasks': selections}
    previous = _load_idempotent(connection, request_key, 'practice_abandon', payload)
    if previous:
        return previous
    task_ids = [item['id'] for item in selections]
    if not 1 <= len(task_ids) <= 200 or len(set(task_ids)) != len(task_ids):
        raise ValueError('请选择1至200道不重复的待练题')
    for item in selections:
        task = connection.execute('SELECT status,origin,cancelled_at FROM task WHERE id=?', (item['id'],)).fetchone()
        if not task or task['origin'] not in {'daily', 'free_practice'}:
            raise ValueError('只能放弃每日或自由练习中的待练题')
        if (task['status'] not in {'pending', 'in_progress'} or task['status'] != item['status']
                or task['cancelled_at'] != item.get('cancelled_at')):
            raise IdempotencyConflictError('题目状态已变化，本次没有放弃任何题；请重新读取后再决定')
        if connection.execute('SELECT 1 FROM attempt WHERE task_id=? AND submitted_at IS NOT NULL '
                              "UNION ALL SELECT 1 FROM interview_turn it JOIN interview_session s "
                              "ON s.id=it.session_id WHERE s.task_id=? AND it.role='user' LIMIT 1",
                              (item['id'], item['id'])).fetchone():
            raise ValueError('已有提交记录的题不能作为未练题放弃，请查看原记录')
    now = datetime.now(UTC).isoformat()
    retire_tasks(connection, task_ids)
    connection.executemany('UPDATE task SET cancelled_at=? WHERE id=?', [(now, task_id) for task_id in task_ids])
    result = {'task_ids': task_ids, 'status': 'cancelled'}
    _save_idempotent(connection, request_key, 'practice_abandon', payload, result, now)
    return result


@atomic
def recover_practice(connection, task_id, expected_cancelled_at, request_key):
    """Explicitly resume one unsubmitted archived task, keeping its original version and draft."""
    if not request_key or len(request_key) > 200:
        raise ValueError('请求标识不能为空或超过200字符')
    payload = {'id': task_id, 'cancelled_at': expected_cancelled_at}
    previous = _load_idempotent(connection, request_key, 'practice_recover', payload)
    if previous:
        return previous
    task = connection.execute('SELECT * FROM task WHERE id=?', (task_id,)).fetchone()
    if not task or task['origin'] not in {'daily', 'free_practice'}:
        raise ValueError('只能找回每日或自由练习的未提交任务')
    if task['status'] != 'cancelled' or task['cancelled_at'] != expected_cancelled_at:
        raise IdempotencyConflictError('任务状态已变化，请重新读取后再决定；本次没有恢复任务')
    if connection.execute('SELECT 1 FROM attempt WHERE task_id=? AND submitted_at IS NOT NULL '
                          "UNION ALL SELECT 1 FROM interview_turn it JOIN interview_session s "
                          "ON s.id=it.session_id WHERE s.task_id=? AND it.role='user' LIMIT 1",
                          (task_id, task_id)).fetchone():
        raise ValueError('这次任务已有提交记录，请查看原记录；需要再练时重新安排')
    if connection.execute("SELECT 1 FROM task WHERE question_id=? AND status IN ('pending','in_progress')",
                          (task['question_id'],)).fetchone():
        raise ValueError('这道题已有待练任务，请先继续已有练习，避免重复安排')
    draft = connection.execute('SELECT 1 FROM attempt WHERE task_id=? AND submitted_at IS NULL', (task_id,)).fetchone()
    status = 'in_progress' if draft or task['started_at'] else 'pending'
    # Retain the historical cancellation timestamp; the recovery receipt records this transition.
    connection.execute('UPDATE task SET status=? WHERE id=?', (status, task_id))
    result = {'task_ids': [task_id], 'status': status}
    _save_idempotent(connection, request_key, 'practice_recover', payload, result, datetime.now(UTC).isoformat())
    return result
