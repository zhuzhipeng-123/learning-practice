"""Read learning facts across entries without exposing saved answers by default."""


from app.learning.review import REQUIRED_VALID_PASSES
from app.learning.review_schedule import schedule_states


def question_history(connection, question_id, page=1):
    from app.learning.reference_state import verification
    question = connection.execute(
        'SELECT q.*,v.prompt,v.reference_text,v.category_path FROM question q JOIN question_version v ON v.id=q.current_version_id WHERE q.id=?',
        (question_id,),
    ).fetchone()
    if not question:
        return None
    where = ' FROM attempt a JOIN task t ON t.id=a.task_id WHERE t.question_id=? AND a.submitted_at IS NOT NULL'
    total = connection.execute('SELECT COUNT(*)' + where, (question_id,)).fetchone()[0]
    attempts = connection.execute(
        "SELECT a.id,a.task_id,a.activity_date,a.submitted_at,"
        "CASE WHEN a.entry_mode='interview' THEN 'interview' ELSE t.origin END origin, "
        '(SELECT verdict FROM evaluation e WHERE e.attempt_id=a.id AND e.adopted=1) verdict, a.code_self_result, '
        "trim(COALESCE(a.note,''))!='' has_note, "
        "(SELECT s.submission_coverage FROM theory_attempt_state s WHERE s.attempt_id=a.id AND s.presentation='guided') guided_coverage, "
        '(a.answer_text IS NULL AND a.code_self_result IS NULL AND '
        'EXISTS(SELECT 1 FROM mastery_assessment m WHERE m.attempt_id=a.id)) explicit_unable' + where +
        ' ORDER BY a.submitted_at DESC,a.rowid DESC LIMIT 40 OFFSET ?', (question_id, (page-1)*40),
    ).fetchall()
    rounds = connection.execute('SELECT r.*,COUNT(p.id) passes,MIN(p.submitted_at) first_pass,MAX(p.submitted_at) last_pass FROM review_round r LEFT JOIN valid_review_pass p ON p.review_round_id=r.id WHERE r.question_id=? GROUP BY r.id ORDER BY r.started_at DESC', (question_id,)).fetchall()
    schedules = schedule_states(connection, round_ids=[row['id'] for row in rounds])
    return {'question': question, 'attempts': attempts, 'page': page, 'has_more': page*40 < total,
            'reference_verification': verification(connection, question['current_version_id']),
            'versions': connection.execute('SELECT id,prompt,category_path,created_at,change_summary,material_status FROM question_version WHERE question_id=? ORDER BY rowid DESC', (question_id,)).fetchall(),
            'sessions': connection.execute('SELECT s.* FROM interview_session s JOIN task t ON t.id=s.task_id WHERE t.question_id=? ORDER BY s.created_at DESC', (question_id,)).fetchall(),
            'rounds': rounds, 'schedules': schedules, 'legacy_required_passes': REQUIRED_VALID_PASSES,
            'derived_from': connection.execute('SELECT * FROM interview_derivation WHERE question_id=?', (question_id,)).fetchone(),
            'children': connection.execute('SELECT d.question_id,v.prompt FROM interview_derivation d JOIN question q ON q.id=d.question_id JOIN question_version v ON v.id=q.current_version_id WHERE d.parent_question_id=?', (question_id,)).fetchall()}
