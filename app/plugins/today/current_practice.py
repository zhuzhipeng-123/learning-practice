"""Explicit daily batches preserve unfinished practice and frozen receipts."""

import json
import random
from datetime import UTC, datetime

from app.config import local_timezone_name
from app.core.idempotency import IdempotencyConflictError, _load_idempotent, _save_idempotent
from app.learning.daily_context import composition, freeze_daily_contexts
from app.learning.learning_clock import local_today
from app.learning.theory_design_dispatch import collect_daily_designs
from app.learning.theory_scope import canonical_quotas, resolve_scope
from app.plugins.today.tasks import _select_questions, _validate_targets
from app.storage.ids import new_id
from app.storage.transactions import atomic


def _latest_daily_batch(connection, plan_id):
    if not plan_id:
        return None
    row = connection.execute("SELECT result_json FROM idempotency_record WHERE operation='daily_batch' "
        "AND json_extract(result_json,'$.plan_id')=? ORDER BY rowid DESC LIMIT 1", (plan_id,)).fetchone()
    return json.loads(row[0]) if row else None


def current_daily_batch(connection, plan_id):
    result = _latest_daily_batch(connection, plan_id)
    if result and str(result.get('batch_key', '')).startswith('daily-auto:'):
        return None
    return result


def confirmed_daily_preference_plan(connection, day):
    row = connection.execute(
        "SELECT p.*,COALESCE(json_extract(r.result_json,'$.old_percent'),40) old_percent FROM idempotency_record r JOIN daily_plan p "
        "ON p.id=json_extract(r.result_json,'$.plan_id') "
        "WHERE r.operation='daily_batch' AND p.plan_date<=? "
        "AND json_extract(r.result_json,'$.batch_key') NOT LIKE 'daily-auto:%' "
        "ORDER BY p.plan_date DESC,r.rowid DESC LIMIT 1",
        (day.isoformat(),),
    ).fetchone()
    return dict(row) if row else None


def legacy_daily_batch(connection, plan_id):
    result = _latest_daily_batch(connection, plan_id)
    if result and str(result.get('batch_key', '')).startswith('daily-auto:'):
        return result
    return None


@atomic
def restore_daily(connection):
    day = local_today()
    plan = connection.execute('SELECT id FROM daily_plan WHERE plan_date=?', (day.isoformat(),)).fetchone()
    current = current_daily_batch(connection, plan[0]) if plan else None
    if current:
        return current
    return None


@atomic
def adopt_legacy_daily_batch(connection, day, request_key, expected_batch):
    payload = {'day': day.isoformat(), 'legacy_batch': expected_batch}
    previous = _load_idempotent(connection, request_key, 'daily_batch', payload)
    if previous:
        return previous
    if day != local_today():
        raise ValueError('日期已变化，请回到今天重新选择；旧页面输入仍保留')
    plan = connection.execute('SELECT id FROM daily_plan WHERE plan_date=?', (day.isoformat(),)).fetchone()
    legacy = legacy_daily_batch(connection, plan[0] if plan else None)
    if not legacy or legacy.get('batch_key') != expected_batch:
        raise IdempotencyConflictError('旧题单状态已变化，请重新读取今天页面后再决定')
    task_ids = legacy.get('task_ids') or []
    if not task_ids:
        raise ValueError('旧题单没有可恢复题目，请重新安排')
    placeholders = ','.join('?' for _ in task_ids)
    available = connection.execute(
        "SELECT COUNT(*) FROM task WHERE plan_id=? AND origin='daily' AND status!='cancelled' "
        f"AND id IN ({placeholders})",
        (plan[0], *task_ids),
    ).fetchone()[0]
    if available != len(task_ids):
        raise ValueError('旧题单已不完整，请重新安排；已提交的学习记录仍保留')
    now = datetime.now(UTC).isoformat()
    result = {**legacy, 'batch_key': request_key, 'adopted_from': expected_batch}
    _save_idempotent(connection, request_key, 'daily_batch', payload, result, now)
    return result


@atomic
def draw_daily_batch(connection, day, code_target, theory_target, quotas, request_key, expected_batch=None,
                     theory_scope=None, theory_catalog_version=None, old_percent=None, *, design_tasks=None):
    payload = {'day': day.isoformat(), 'code_target': code_target, 'theory_target': theory_target,
               'quotas': quotas, 'expected_batch': expected_batch}
    if theory_scope is not None or theory_catalog_version is not None:
        payload.update(theory_scope=theory_scope, theory_catalog_version=theory_catalog_version)
    if old_percent is not None:
        payload['old_percent'] = old_percent
    previous = _load_idempotent(connection, request_key, 'daily_batch', payload)
    if previous:
        if design_tasks is not None:
            design_tasks.extend(previous['task_ids'])
        return previous
    old_percent = 40 if old_percent is None else old_percent
    if type(old_percent) is not int or not 0 <= old_percent <= 100:
        raise ValueError('旧题比例必须是0–100的整数')
    if day != local_today():
        raise ValueError('日期已变化，请回到今天重新出题')
    plan = connection.execute('SELECT id FROM daily_plan WHERE plan_date=?', (day.isoformat(),)).fetchone()
    saved_plan = confirmed_daily_preference_plan(connection, day)
    previous_scope = json.loads(saved_plan['theory_scope_json'] or '{}') if saved_plan else None
    scope = resolve_scope(connection, theory_scope, theory_catalog_version, theory_target, previous_scope)
    quotas = canonical_quotas(quotas, scope)
    _validate_targets(code_target, theory_target, quotas, scope)
    current = current_daily_batch(connection, plan[0]) if plan else None
    if expected_batch is not None and expected_batch != (current['batch_key'] if current else ''):
        raise IdempotencyConflictError('题单已在其他页面更新，请刷新后再决定是否出新一批')
    selected, shortages = _select_questions(connection, code_target, theory_target, quotas, random.Random(), scope=scope,
                                            old_percent=old_percent)
    if (code_target or theory_target) and not selected:
        raise ValueError('当前范围没有可新增的题目；原题单已保留，请先继续已有练习，或调整范围、更新题库')
    plan_id, now = plan[0] if plan else new_id('plan'), datetime.now(UTC).isoformat()
    if not plan:
        connection.execute(
            "INSERT INTO daily_plan(id,plan_date,timezone,code_target,theory_target,added_target,allocation_json,created_at,theory_scope_json) "
            "VALUES (?,?,?,?,?,0,?,?,?)",
            (
                plan_id,
                day.isoformat(),
                local_timezone_name(),
                code_target,
                theory_target,
                json.dumps(quotas),
                now,
                json.dumps(scope, ensure_ascii=False, sort_keys=True),
            ),
        )
    else:
        connection.execute('UPDATE daily_plan SET code_target=?,theory_target=?,allocation_json=?,theory_scope_json=? WHERE id=?',
                           (code_target, theory_target, json.dumps(quotas),
                            json.dumps(scope, ensure_ascii=False, sort_keys=True), plan_id))
    task_ids = []
    for question in selected:
        task_id = new_id('task')
        connection.execute("INSERT INTO task VALUES (?,?,?,?,'daily','base','pending',?,NULL,NULL,NULL)",
                           (task_id, plan_id, question['id'], question['current_version_id'], now))
        task_ids.append(task_id)
    result = {'plan_id': plan_id, 'batch_key': request_key, 'task_ids': task_ids, 'shortages': shortages,
              'selection_policy': 'due-review-v2',
              'theory_scope': scope}
    result['daily_contexts'] = freeze_daily_contexts(connection, task_ids, selected=selected)
    result['old_percent'] = old_percent
    result['composition'] = composition(result['daily_contexts'], old_percent)
    collect_daily_designs(connection, task_ids, design_tasks)
    _save_idempotent(connection, request_key, 'daily_batch', payload, result, now)
    return result
