from app.core.model_jobs import ModelJobError
from app.learning.dialogue_evidence import unanswered_questions
from app.learning.learning_clock import utc_bounds_for_local_days
from app.learning.reflections import activity_timeline
from app.learning.theory_design_evidence import whole_answer


def reflection_context(connection, day):
    timeline = activity_timeline(connection, day)
    start_at, end_at = utc_bounds_for_local_days(day, day)
    turns = [dict(row) for row in connection.execute(
        "SELECT it.id,it.session_id,it.role,it.content,v.prompt AS main_question,t.question_id,"
        "EXISTS(SELECT 1 FROM model_job j WHERE j.result_id=it.id AND j.purpose='interview_feedback') AS is_feedback "
        "FROM interview_turn it JOIN interview_session s ON s.id=it.session_id "
        "JOIN task t ON t.id=s.task_id JOIN question_version v ON v.id=s.question_version_id "
        "WHERE julianday(it.created_at)>=julianday(?) AND julianday(it.created_at)<julianday(?) "
        "AND NOT EXISTS (SELECT 1 FROM model_job j WHERE j.result_id=it.id "
        "AND j.purpose='interview_feedback') ORDER BY it.rowid", (start_at, end_at))]
    evaluations = [dict(row) for row in connection.execute("SELECT e.id,e.attempt_id,e.verdict,e.raw_json FROM evaluation e "
                                                          "JOIN attempt a ON a.id=e.attempt_id WHERE a.activity_date=? "
                                                          "AND e.adopted=1 ORDER BY e.rowid", (day.isoformat(),))]
    for turn in turns:
        if turn['role'] != 'user':
            continue
        preceding = connection.execute("SELECT p.id,p.content FROM interview_turn p WHERE p.session_id=? "
            "AND p.role='assistant' AND p.rowid<(SELECT rowid FROM interview_turn WHERE id=?) "
            "AND NOT EXISTS(SELECT 1 FROM model_job j WHERE j.result_id=p.id AND j.purpose='interview_feedback') "
            "ORDER BY p.rowid DESC LIMIT 1", (turn['session_id'], turn['id'])).fetchone()
        turn['answered_question'] = dict(preceding) if preceding else {'content': turn['main_question']}
    records = [*timeline["attempts"], *turns, *evaluations]
    if not timeline['activity_units']:
        raise ModelJobError("当天没有可用于反思的学习记录")
    adopted = {item['attempt_id']: item['verdict'] for item in evaluations}
    wrong = []
    for item in timeline['attempts']:
        if 'theory_design' in item:
            snapshot = item['theory_design']
            if not snapshot:
                item['assessment_status'] = '分题快照暂不可核验'
                continue
            if snapshot['coverage_status'] != 'full' or (
                adopted.get(item['id']) == 'aligned' and not whole_answer(snapshot)
            ):
                item['assessment_status'] = '局部练习，按各小问的实际作答状态回顾'
                continue
        if item['explicit_unable'] or item['code_self_result'] == 'cannot_solve' or adopted.get(item['id']) == 'needs_review':
            wrong.append(item)
        level = {'unknown': '不会', 'vague': '还不熟练', 'partial': '还不熟练', 'proficient': '熟练'}.get(item['mastery_level'])
        if item['explicit_unable']:
            item['assessment_status'] = f'明确不会，掌握程度：{level}'
        else:
            item['assessment_status'] = ('自评会做' if item['code_self_result'] == 'can_solve' else '自评不会，已知薄弱点') if item['code_self_result'] else {
            'aligned':'已采用通过', 'needs_review':'已采用需复习', 'unable_to_assess':'依据不足',
            }.get(adopted.get(item['id']), '待评价')
        item['code_self_result'] = {'can_solve': '会', 'cannot_solve': '不会'}.get(item['code_self_result'])
    practice_format = '代码练习在外部编写代码，本应用只记录会做/不会做与可选备注；八股有文字回答。unanswered_question_ids 中的追问没有后续用户回答，只能说尚未作答和检验，不能说已经回应或答错。'
    if any('theory_design' in item for item in timeline['attempts']):
        practice_format += '分题记录以 theory_design 中实际问法和用户原文为准；明确不会是学习者自述，不是答错。局部练习只说明已练的小问，不判断整题掌握。评价与反馈来自独立记录，不当作用户作答。'
    return {"activity_date": day.isoformat(), "activity_units": timeline["activity_units"], "records": records, 'wrong_answers': wrong,
            'unanswered_question_ids': unanswered_questions(turns), 'practice_format': practice_format}
