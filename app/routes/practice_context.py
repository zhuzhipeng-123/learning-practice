"""Assemble the frozen practice-page data without HTTP or rendering decisions."""

import json

from app.learning.daily_context import daily_contexts
from app.learning.source_context import source_contexts
from app.learning.theory_design_contract import question_before_answer, topic_question


def practice_page_context(database, task_id: str, record_id: str | None = None):
    from app.learning.reference_state import verification
    task = database.execute(
        "SELECT t.*,p.plan_date, q.question_type,q.is_classic, q.current_version_id, v.prompt, v.reference_text, "
        "v.material_status, v.category_path,v.review_basis_id "
        "FROM task t JOIN daily_plan p ON p.id=t.plan_id JOIN question q ON q.id=t.question_id "
        "JOIN question_version v ON v.id=t.question_version_id WHERE t.id=?",
        (task_id,),
    ).fetchone()
    if task is None:
        return None
    resource = database.execute("SELECT materials_json FROM version_resources WHERE version_id=?",
                                (task["question_version_id"],)).fetchone()
    materials = json.loads(resource[0]) if resource else []
    latest = database.execute("SELECT * FROM attempt WHERE task_id=? ORDER BY rowid DESC LIMIT 1",
                              (task_id,)).fetchone()
    record = database.execute(
        "SELECT id,note FROM attempt WHERE task_id=? AND id=? AND question_version_id=? AND submitted_at IS NOT NULL",
        (task_id, record_id, task['question_version_id']),
    ).fetchone() if record_id is not None else latest if latest and latest['submitted_at'] else None
    theory_design = database.execute(
        "SELECT d.id,s.presentation,d.coverage_status,s.submission_coverage,d.public_json FROM theory_task_design d "
        "LEFT JOIN theory_attempt_state s ON s.design_id=d.id AND s.attempt_id=? "
        "WHERE d.task_id=? AND (s.presentation='guided' OR "
        "(? IS NULL AND coalesce(d.error_code,'')!='original_kept'))",
        (latest['id'] if latest else None, task_id, latest['id'] if latest else None),
    ).fetchone() if task['question_type'] == 'theory' else None
    interview_session = database.execute(
        "SELECT id FROM interview_session WHERE task_id=? ORDER BY rowid DESC LIMIT 1", (task_id,),
    ).fetchone() if latest and latest['entry_mode'] == 'interview' else None
    job = database.execute("SELECT j.* FROM model_job j JOIN evaluation_job_target target ON target.job_id=j.id "
                           "JOIN attempt a ON a.id=target.attempt_id WHERE a.task_id=? "
                           "ORDER BY a.rowid DESC,j.rowid DESC LIMIT 1", (task_id,)).fetchone()
    active_review_round = database.execute(
        "SELECT id,review_basis_id FROM review_round WHERE question_id=? AND status='active'",
        (task['question_id'],)).fetchone()
    from app.learning.review_schedule import schedule_states
    review_schedule = (schedule_states(database, round_ids=[active_review_round['id']]).get(active_review_round['id'])
                       if active_review_round else None)
    return {
        'source_context': source_contexts(database,[task["question_version_id"]])[task["question_version_id"]],
        'task': task,
        'theory_design': theory_design,
        'question_before_answer': question_before_answer(task['prompt']) if task['question_type'] == 'theory' else None,
        'topic_question': topic_question(task['prompt']) if task['question_type'] == 'theory' else None,
        'saved_questions': ([part['question'] for part in json.loads(theory_design['public_json'])['parts']]
                            if theory_design and theory_design['presentation'] == 'guided'
                            and task['status'] in {'completed', 'cancelled'} else []),
        'materials': materials,
        'latest': latest,
        'job': job,
        'interview_session': interview_session,
        'prior_note': daily_contexts(database, [task], include_other_origins=True).get(task_id),
        'record': record,
        'selected_record': record_id,
        'review_basis_conflict': bool(active_review_round and
                        active_review_round['review_basis_id'] != task['review_basis_id']),
        'active_review_round': active_review_round,
        'review_schedule': review_schedule,
        'mastery': database.execute('SELECT id,level FROM mastery_assessment WHERE question_id=? '
                        'AND review_basis_id=? ORDER BY rowid DESC LIMIT 1',
                        (task['question_id'], task['review_basis_id'])).fetchone(),
        'explicit_unable': bool(latest and latest['answer_text'] is None and latest['code_self_result'] is None and database.execute(
                        'SELECT 1 FROM mastery_assessment WHERE attempt_id=?', (latest['id'],)).fetchone()),
        'has_correction': bool(database.execute('SELECT 1 FROM reference_correction WHERE version_id=?', (task['question_version_id'],)).fetchone()),
        'reference_verification': verification(database, task['question_version_id']),
        'next_task': database.execute("SELECT t.id,(SELECT s.id FROM interview_session s WHERE s.task_id=t.id AND s.status='active' "
                        "AND NOT EXISTS(SELECT 1 FROM attempt a WHERE a.task_id=t.id AND a.submitted_at IS NULL) ORDER BY s.rowid DESC LIMIT 1) session_id "
                        "FROM task t WHERE t.plan_id=? AND t.origin=? AND t.id!=? AND t.status IN ('pending','in_progress') ORDER BY t.created_at LIMIT 1",
                        (task['plan_id'], task['origin'], task_id)).fetchone(),
        'interview_derivation': database.execute('SELECT * FROM interview_derivation WHERE question_id=?', (task['question_id'],)).fetchone(),
        'adopted': database.execute('SELECT id,verdict FROM evaluation WHERE attempt_id=? AND adopted=1', (latest['id'],)).fetchone() if latest else None,
        'counted': bool(database.execute('SELECT 1 FROM valid_review_pass WHERE attempt_id=?', (latest['id'],)).fetchone()) if latest else False,
        'derivation': database.execute('SELECT v.prompt FROM question_derivation d JOIN question_version v ON v.id=d.base_version_id WHERE d.question_id=?', (task['question_id'],)).fetchone(),
    }
