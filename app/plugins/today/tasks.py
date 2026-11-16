import json
import random
import sqlite3
from datetime import UTC, date, datetime
from typing import Any

from app.config import local_timezone_name
from app.core.idempotency import _load_idempotent, _save_idempotent
from app.learning.daily_context import composition, freeze_daily_contexts
from app.learning.task_allocation import _plan_result
from app.learning.theory_design_dispatch import collect_daily_designs
from app.learning.theory_scope import (
    canonical_quotas,
    is_descendant,
    question_allowed,
    resolve_scope,
)
from app.storage.ids import new_id
from app.storage.transactions import atomic, transaction


class CandidateShortageError(RuntimeError):
    """The requested fixed allocation cannot be satisfied."""


@atomic
def create_daily_plan(
    connection: sqlite3.Connection,
    plan_date: date,
    code_target: int,
    theory_target: int,
    module_quotas: dict[str, int],
    request_key: str,
    random_seed: int | None = None,
    required_date: date | None = None,
    theory_scope: list[str] | None = None,
    theory_catalog_version: str | None = None,
    *, design_tasks=None,
) -> dict[str, Any]:
    payload = {
        "date": plan_date.isoformat(),
        "code_target": code_target,
        "theory_target": theory_target,
        "module_quotas": module_quotas,
    }
    if theory_scope is not None or theory_catalog_version is not None:
        payload.update(theory_scope=theory_scope, theory_catalog_version=theory_catalog_version)
    existing = _load_idempotent(connection, request_key, "create_daily_plan", payload)
    if existing is not None:
        if design_tasks is not None:
            design_tasks.extend(row['id'] for row in existing['tasks'])
        return existing
    if required_date is not None and plan_date != required_date:
        raise ValueError('日期已变化，请回到今天安排练习')
    current = connection.execute(
        "SELECT id,code_target,theory_target FROM daily_plan WHERE plan_date=?",
        (plan_date.isoformat(),),
    ).fetchone()
    if current is not None and (current["code_target"] or current["theory_target"] or not (code_target or theory_target)):
        result = _plan_result(connection, current["id"])
        _save_idempotent(connection, request_key, 'create_daily_plan', payload, result, datetime.now().astimezone().isoformat())
        return result
    scope = resolve_scope(connection, theory_scope, theory_catalog_version, theory_target)
    module_quotas = canonical_quotas(module_quotas, scope)
    _validate_targets(code_target, theory_target, module_quotas, scope)
    selected, shortages = _select_questions(
        connection,
        code_target,
        theory_target,
        module_quotas,
        random.Random(random_seed),
        scope=scope,
    )
    plan_id = current["id"] if current else new_id("plan")
    now = datetime.now().astimezone().isoformat()
    with transaction(connection):
        if current:
            connection.execute("UPDATE daily_plan SET code_target=?,theory_target=?,allocation_json=?,theory_scope_json=? WHERE id=?",
                               (code_target, theory_target, json.dumps(module_quotas, ensure_ascii=False, sort_keys=True),
                                json.dumps(scope, ensure_ascii=False, sort_keys=True), plan_id))
        else:
            connection.execute(
            "INSERT INTO daily_plan(id,plan_date,timezone,code_target,theory_target,added_target,allocation_json,created_at,theory_scope_json) "
            "VALUES (?, ?, ?, ?, ?, 0, ?, ?, ?)",
            (
                plan_id,
                plan_date.isoformat(),
                local_timezone_name(),
                code_target,
                theory_target,
                json.dumps(module_quotas, ensure_ascii=False, sort_keys=True),
                now,
                json.dumps(scope, ensure_ascii=False, sort_keys=True),
            ),
        )
        task_ids = []
        for question in selected:
            task_id = new_id('task')
            task_ids.append(task_id)
            connection.execute(
                "INSERT INTO task VALUES (?, ?, ?, ?, 'daily', 'base', 'pending', ?, NULL, NULL, NULL)",
                (
                    task_id,
                    plan_id,
                    question["id"],
                    question["current_version_id"],
                    now,
                ),
            )
        result = _plan_result(connection, plan_id)
        result["shortages"] = shortages
        result['daily_contexts'] = freeze_daily_contexts(connection, [row['id'] for row in result['tasks']], selected=selected)
        result['composition'] = composition(result['daily_contexts'])
        collect_daily_designs(connection, task_ids, design_tasks)
        _save_idempotent(connection, request_key, "create_daily_plan", payload, result, now)
    return result


def _validate_targets(code_target: int, theory_target: int, quotas: dict[str, int], scope=None) -> None:
    if code_target < 0 or theory_target < 0 or any(value < 0 for value in quotas.values()):
        raise ValueError("targets cannot be negative")
    if sum(quotas.values()) > theory_target:
        raise ValueError("module quotas exceed the theory target")
    paths = list(quotas)
    for index, left in enumerate(paths):
        for right in paths[index + 1 :]:
            overlap = (is_descendant(left, right, scope) or is_descendant(right, left, scope)) if scope else (
                left.startswith(right + " > ") or right.startswith(left + " > "))
            if overlap:
                raise ValueError("parent and child module quotas overlap")


def _select_questions(
    connection: sqlite3.Connection,
    code_target: int,
    theory_target: int,
    quotas: dict[str, int],
    generator: random.Random,
    exclude_ids: set[str] | None = None,
    scope=None,
    old_percent=40,
) -> tuple[list[sqlite3.Row], dict[str, int]]:
    from app.learning.review_schedule import schedule_states
    schedules = schedule_states(connection, now=datetime.now(UTC))
    rows = connection.execute(
        "SELECT q.id, q.question_type, v.id current_version_id, v.category_path,b.source_id,b.main_anchor_block_id, "
        "r.id review_round_id, r.review_basis_id round_basis_id, v.review_basis_id, "
        "(q.first_submitted_at IS NULL AND NOT EXISTS (SELECT 1 FROM attempt a JOIN task t ON t.id=a.task_id "
        "WHERE t.question_id=q.id AND a.submitted_at IS NOT NULL)) is_new "
        "FROM question q LEFT JOIN review_round r ON r.question_id=q.id AND r.status='active' "
        "JOIN question_version v ON v.id=q.current_version_id "
        "LEFT JOIN source_binding b ON b.question_id=q.id AND b.active=1 "
        "WHERE q.source_kind='feishu' AND q.source_status='active' "
        "AND v.material_status IN ('complete','verified','text_complete') "
        "AND NOT EXISTS (SELECT 1 FROM task pending WHERE pending.question_id=q.id "
        "AND pending.status IN ('pending', 'in_progress')) "
        "AND NOT EXISTS (SELECT 1 FROM interview_session s JOIN task it ON it.id=s.task_id "
        "WHERE it.question_id=q.id AND s.status='active')",
    ).fetchall()
    rows = [dict(row) for row in rows if row['id'] not in (exclude_ids or set()) and
            ((row['round_basis_id'] == row['review_basis_id'] and schedules.get(row['review_round_id'], {}).get('eligible_now'))
             if row['review_round_id'] else row['is_new'])]
    for row in rows:
        row['is_new'] = row['review_round_id'] is None
    selected: list[sqlite3.Row] = []
    shortages: dict[str, int] = {}
    code_rows = [row for row in rows if row["question_type"] == "code"]
    selected.extend(_sample(generator, code_rows, code_target))
    if len(code_rows) < code_target:
        shortages["code"] = code_target - len(code_rows)
    theory_rows = [row for row in rows if row["question_type"] == "theory" and (
        scope is None or question_allowed(row['id'], row['source_id'], row['main_anchor_block_id'], scope))]
    used_ids = {row["id"] for row in selected}
    for path, target in quotas.items():
        candidates = [
            row
            for row in theory_rows
            if row["id"] not in used_ids and _question_matches_quota(row, path, scope)
        ]
        chosen = _sample(generator, candidates, target)
        selected.extend(chosen)
        used_ids.update(row["id"] for row in chosen)
        if len(chosen) < target:
            shortages[path] = target - len(chosen)
    remaining_target = theory_target - sum(quotas.values())
    remaining = [row for row in theory_rows if row["id"] not in used_ids]
    selected.extend(_sample(generator, remaining, remaining_target))
    actual_theory = sum(row["question_type"] == "theory" for row in selected)
    if actual_theory < theory_target:
        shortages["unallocated"] = theory_target - actual_theory
    _balance_mix(selected, code_rows + theory_rows, quotas, scope, generator, old_percent)
    return selected, shortages


def _balance_mix(selected, candidates, quotas, scope, generator, old_percent=40):
    """Exchange within type/quota constraints until the closest feasible 60/40 mix."""
    groups = {row['id']: next((path for path in quotas if row['question_type'] == 'theory'
        and _question_matches_quota(row, path, scope)), None) for row in candidates}
    minimums = {path: min(target, sum(groups[row['id']] == path for row in candidates))
                for path, target in quotas.items()}
    if type(old_percent) is not int or not 0 <= old_percent <= 100:
        raise ValueError('旧题比例必须是0–100的整数')
    target = len(selected) - (len(selected) * old_percent + 50) // 100
    while True:
        current = sum(row['is_new'] for row in selected)
        if current == target:
            return
        want_new = current < target
        selected_ids = {row['id'] for row in selected}
        counts = {path: sum(groups[row['id']] == path for row in selected) for path in quotas}
        available = [row for row in candidates if row['id'] not in selected_ids and bool(row['is_new']) == want_new]
        drops = list(range(len(selected)))
        generator.shuffle(drops)
        for index in drops:
            old = selected[index]
            if bool(old['is_new']) == want_new:
                continue
            group = groups[old['id']]
            choices = [row for row in available if row['question_type'] == old['question_type'] and
                (group is None or counts[group] > minimums[group] or groups[row['id']] == group)]
            if choices:
                selected[index] = generator.choice(choices)
                break
        else:
            return


@atomic
def fill_daily_plan(connection, plan_id, module_quotas=None, theory_scope=None, theory_catalog_version=None, *, design_tasks=None):
    plan = connection.execute("SELECT * FROM daily_plan WHERE id=?", (plan_id,)).fetchone()
    if plan is None:
        raise ValueError("今日计划不存在")
    assigned = connection.execute("SELECT t.question_id,q.question_type,v.category_path FROM task t "
                                  "JOIN question q ON q.id=t.question_id JOIN question_version v ON v.id=t.question_version_id "
                                  "WHERE t.plan_id=? AND t.target_kind='base' AND t.status!='cancelled'", (plan_id,)).fetchall()
    previous_scope = json.loads(plan['theory_scope_json'] or '{}')
    scope = resolve_scope(connection, theory_scope, theory_catalog_version, plan['theory_target'], previous_scope)
    quotas = canonical_quotas(json.loads(plan["allocation_json"]), scope)
    requested_quotas = canonical_quotas(module_quotas, scope) if module_quotas is not None else quotas
    if (theory_scope is not None and previous_scope and
            scope['selected_ids'] != previous_scope.get('selected_ids') and
            any(row["question_type"] == "theory" for row in assigned)):
        raise ValueError("已有八股任务，模块范围已固定；请在新题单中调整")
    if requested_quotas != quotas:
        if any(row["question_type"] == "theory" for row in assigned):
            raise ValueError("已有八股任务，模块分配已固定；补齐不会改动原分配")
        quotas = requested_quotas
    _validate_targets(plan["code_target"], plan["theory_target"], quotas, scope)
    connection.execute("UPDATE daily_plan SET allocation_json=?,theory_scope_json=? WHERE id=?",
                       (json.dumps(quotas, ensure_ascii=False), json.dumps(scope, ensure_ascii=False), plan_id))
    remaining = {path: max(0, count - sum(row["question_type"] == "theory" and
                 _assigned_matches_quota(connection, row, path, scope) for row in assigned))
                 for path, count in quotas.items()}
    code = max(0, plan["code_target"] - sum(row["question_type"] == "code" for row in assigned))
    theory = max(0, plan["theory_target"] - sum(row["question_type"] == "theory" for row in assigned))
    selected, shortages = _select_questions(connection, code, theory, remaining, random.Random(),
                                            {row["question_id"] for row in assigned}, scope)
    task_ids = []
    for row in selected:
        task_id = new_id('task')
        connection.execute("INSERT INTO task VALUES (?,?,?,?,'daily','base','pending',?,NULL,NULL,NULL)",
                           (task_id, plan_id, row["id"], row["current_version_id"], datetime.now().astimezone().isoformat()))
        task_ids.append(task_id)
    if task_ids:
        collect_daily_designs(connection, task_ids, design_tasks)
        snapshot = {'plan_id': plan_id, 'daily_contexts': freeze_daily_contexts(connection, task_ids, selected=selected)}
        _save_idempotent(connection, new_id('daily-context'), 'daily_context_snapshot',
                         {'task_ids': task_ids}, snapshot, datetime.now().astimezone().isoformat())
    return {**_plan_result(connection, plan_id), "shortages": shortages, "filled": len(selected)}


def _sample(generator: random.Random, rows: list[sqlite3.Row], count: int) -> list[sqlite3.Row]:
    return generator.sample(rows, min(count, len(rows)))


def _question_matches_quota(row, module, scope):
    if scope is None:
        return row['category_path'] == module or row['category_path'].startswith(module + ' > ')
    mapping = scope.get('question_modules', {})
    from app.learning.theory_scope import module_id
    question_module = mapping.get(module_id(row['source_id'], row['main_anchor_block_id']))
    return question_module == module or is_descendant(question_module, module, scope)


def _assigned_matches_quota(connection, row, module, scope):
    if row['question_type'] != 'theory':
        return False
    binding = connection.execute(
        'SELECT source_id,main_anchor_block_id FROM source_binding WHERE question_id=? AND active=1',
        (row['question_id'],),
    ).fetchone()
    if not binding:
        return False
    value = {'category_path': row['category_path'], 'source_id': binding['source_id'],
             'main_anchor_block_id': binding['main_anchor_block_id']}
    return _question_matches_quota(value, module, scope)
