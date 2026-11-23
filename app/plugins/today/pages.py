import json

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from app.core.pages import page_context
from app.learning.daily_context import composition, daily_contexts
from app.learning.dashboard import activity_counts, heatmap, theory_document_options
from app.learning.learning_clock import local_today
from app.learning.practice_queue import pending_batches
from app.learning.source_status import saved_source_status as source_status
from app.learning.theory_design_state import card_designs
from app.routes.dependencies import ReadDatabase as Database


def configure_pages(templates):
    router = APIRouter()
    @router.get("/", response_class=HTMLResponse)
    def today_page(request: Request, database: Database):
        from app.learning.theory_scope import document_scope_ids, theory_catalog
        today = local_today()
        plans = database.execute(
            "SELECT p.*, COUNT(t.id) AS assigned, "
            "SUM(CASE WHEN t.status='completed' THEN 1 ELSE 0 END) AS completed "
            "FROM daily_plan p LEFT JOIN task t ON t.plan_id=p.id AND t.status!='cancelled' "
            "GROUP BY p.id ORDER BY p.plan_date DESC LIMIT 7"
        ).fetchall()
        tasks = database.execute(
            "SELECT t.*, v.prompt, q.question_type, (SELECT s.id FROM interview_session s WHERE s.task_id=t.id "
            "AND (s.status='active' OR t.status='completed') AND (t.status='completed' OR NOT EXISTS "
            "(SELECT 1 FROM attempt a WHERE a.task_id=t.id AND a.submitted_at IS NULL)) "
            "ORDER BY s.rowid DESC LIMIT 1) session_id FROM task t "
            "JOIN question q ON q.id=t.question_id "
            "JOIN question_version v ON v.id=t.question_version_id "
            "WHERE t.plan_id=(SELECT id FROM daily_plan WHERE plan_date=?) "
            "AND t.target_kind='base' AND t.status!='cancelled' "
            "ORDER BY t.created_at, t.id",
            (today.isoformat(),),
        ).fetchall()
        current_plan = next((dict(plan) for plan in plans if plan['plan_date'] == today.isoformat()), None)
        plan_id = current_plan['id'] if current_plan else None
        from app.plugins.today.current_practice import (
            confirmed_daily_preference_plan,
            current_daily_batch,
            legacy_daily_batch,
        )

        current_batch = current_daily_batch(database, plan_id) if plan_id else None
        legacy_batch = legacy_daily_batch(database, plan_id) if plan_id else None
        preference_plan = confirmed_daily_preference_plan(database, today)
        batch_visible = bool(current_batch)
        legacy_tasks = [task for task in tasks if task['id'] in legacy_batch['task_ids']] if legacy_batch else []
        tasks = [task for task in tasks if task['id'] in current_batch['task_ids']] if batch_visible else []
        base_tasks = tasks
        queue = pending_batches(database, origin='daily',
                                exclude_ids=[task['id'] for task in [*tasks, *legacy_tasks]])
        queued_tasks = [task for batch in queue for task in batch['tasks']]
        remaining = [task for task in [*queued_tasks, *tasks] if task['status'] in {'pending', 'in_progress'}]
        displayed_tasks = [*tasks, *legacy_tasks, *queued_tasks]
        contexts = daily_contexts(database, displayed_tasks)
        designs = card_designs(database, displayed_tasks)

        def organizing(task):
            return designs.get(task['id'], {}).get('pending', False)

        next_practice = min(remaining, key=lambda task: (task['status'] != 'in_progress',
            organizing(task), task['started_at'] or task['created_at'], task['id']), default=None)
        organizing_theory = any(organizing(task) for task in base_tasks)
        base_counts = {kind: sum(task['question_type'] == kind for task in base_tasks) for kind in ('code', 'theory')}
        catalog = theory_catalog(database)
        saved_scope = json.loads(preference_plan['theory_scope_json'] or '{}') if preference_plan else {}
        selected_scope = saved_scope.get('selected_ids')
        if selected_scope is None:
            selected_scope = [node['id'] for node in catalog['nodes'] if node['parent_id'] is None]
        selected_scope = document_scope_ids(
            [*catalog['nodes'], *saved_scope.get('nodes', [])], selected_scope,
        )
        documents = theory_document_options(database, preserved_scope=saved_scope)
        return templates.TemplateResponse(
            request=request,
            name="today/today.html",
            headers={'Cache-Control': 'no-store'},
            context=page_context(request, plans=plans, tasks=tasks, today=today,
                                 base_tasks=base_tasks, organizing_theory=organizing_theory,
                                 queue_batches=queue, queue_count=len(queued_tasks), pending_total=len(remaining),
                                 next_practice=next_practice,
                                 today_completed=activity_counts(database, today, today, 'daily').get(today.isoformat(), {}).get('total', 0),
                                 daily_contexts=contexts, designs=designs, composition=composition({task['id']: contexts[task['id']] for task in tasks},
                                     (current_batch or {}).get('old_percent',40)),
                                 base_counts=base_counts, base_completed=sum(task['status'] == 'completed' for task in base_tasks),
                                 theory_documents=[node for node in documents if node['total']],
                                 empty_theory_documents=[node for node in documents if not node['total']],
                                 heatmap=heatmap(database, today, 'daily'), sources=source_status(database),
                                 theory_scope=selected_scope, theory_catalog_version=catalog['version'],
                                 plan_preferences=preference_plan,
                                 current_plan=current_plan, current_batch=current_batch, batch_visible=batch_visible,
                                 legacy_batch=legacy_batch, legacy_tasks=legacy_tasks),
        )

    return router
