import random
import sqlite3
from dataclasses import asdict, dataclass
from datetime import UTC, datetime

from app.core.idempotency import _load_idempotent, _save_idempotent
from app.core.plugin_runtime import require_plugin, runtime_token
from app.learning.task_allocation import add_tasks
from app.learning.theory_design_dispatch import prepare_allocated_designs
from app.storage.transactions import atomic


@dataclass(frozen=True)
class FreePracticeResult:
    requested: int
    added: int
    missing: int
    task_ids: list[str]
    source_checked: bool
    used_cache: bool


def find_new_originals(
    connection: sqlite3.Connection,
    theme: str,
    only_new: bool = True,
    question_type: str | None = None,
) -> list[sqlite3.Row]:
    """Find eligible originals without allowing generated fallback questions."""
    rows = connection.execute(
        "SELECT q.id, q.question_type, v.id version_id, v.prompt, v.reference_text, v.category_path "
        "FROM question q JOIN question_version v ON v.id=q.current_version_id "
        "WHERE q.source_kind='feishu' AND q.source_status='active' "
        "AND v.material_status IN ('complete','verified','text_complete') "
        "AND (?=0 OR (q.first_submitted_at IS NULL AND NOT EXISTS (SELECT 1 FROM review_round r "
        "WHERE r.question_id=q.id AND r.status='active'))) "
        "AND (? IS NULL OR q.question_type=?) "
        "AND NOT EXISTS (SELECT 1 FROM task t WHERE t.question_id=q.id "
        "AND t.status IN ('pending', 'in_progress'))",
        (int(only_new), question_type, question_type),
    ).fetchall()
    return [row for row in rows if _matches(row, theme)]


@atomic
def add_free_practice(
    connection: sqlite3.Connection,
    plan_id: str,
    theme: str,
    count: int,
    request_key: str,
    source_checked: bool,
    used_cache: bool,
    random_seed: int | None = None,
    selected_ids: list[str] | None = None,
    only_new: bool = True,
    question_type: str | None = None,
    *, owner_token=None,
) -> FreePracticeResult:
    if owner_token is None:
        owner_token = runtime_token(connection)
    require_plugin(connection, 'free_practice', expected_token=owner_token)
    only_new = True  # Free original practice never turns a submitted original into a new one.
    payload = {"plan_id": plan_id, "theme": theme, "count": count, 'only_new': only_new}
    if question_type is not None:
        if question_type not in {'code', 'theory'}:
            raise ValueError('请选择代码或八股')
        payload['question_type'] = question_type
    previous = _load_idempotent(connection, request_key, "free_practice", payload)
    if previous is not None:
        return FreePracticeResult(**previous)
    if count <= 0:
        raise ValueError("count must be positive")
    candidates = find_new_originals(connection, '' if selected_ids is not None else theme, True, question_type)
    if selected_ids is not None:
        candidates = [row for row in candidates if row['id'] in selected_ids]
        from app.plugins.free_practice.practice_selection import validate_selection_sources
        validate_selection_sources(connection, request_key, candidates)
    generator = random.Random(random_seed)
    selected = generator.sample(candidates, min(count, len(candidates)))
    require_plugin(connection, 'free_practice', expected_token=owner_token)
    task_result = add_tasks(
        connection,
        plan_id,
        [row["id"] for row in selected],
        "free_practice",
        f"free-tasks:{request_key}",
    )
    added = int(task_result["added"])
    result = FreePracticeResult(
        requested=count,
        added=added,
        missing=count - added,
        task_ids=list(task_result["created_task_ids"]),
        source_checked=source_checked,
        used_cache=used_cache,
    )
    prepare_allocated_designs(connection, result.task_ids)
    _save_idempotent(connection, request_key, "free_practice", payload, asdict(result),
                     datetime.now(UTC).isoformat())
    return result


def _matches(row: sqlite3.Row, theme: str) -> bool:
    searchable = " ".join(
        [row["prompt"] or "", row["reference_text"] or "", row["category_path"] or ""]
    ).casefold()
    return theme.casefold() in searchable
