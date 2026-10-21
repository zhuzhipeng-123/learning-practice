"""Explicit access to stored interview references, including legacy answer completion."""

from datetime import UTC, datetime

from app.core.model_json import ModelJSONError, parse_model_json
from app.learning.interview import InterviewError
from app.storage.transactions import transaction


def reference_context(connection, session_id, turn_id=None):
    row = connection.execute('SELECT s.id,s.question_version_id,v.prompt,v.reference_text,v.category_path,t.question_id,q.question_type,q.source_kind,src.wiki_url '
        'FROM interview_session s JOIN task t ON t.id=s.task_id JOIN question_version v ON v.id=s.question_version_id '
        'JOIN question q ON q.id=t.question_id LEFT JOIN source_snapshot ss ON ss.id=v.snapshot_id '
        'LEFT JOIN source src ON src.id=ss.source_id WHERE s.id=?', (session_id,)).fetchone()
    if not row:
        raise InterviewError('面试会话不存在')
    question = row['prompt']
    if turn_id:
        turn = connection.execute("SELECT content FROM interview_turn WHERE id=? AND session_id=? AND role='assistant' "
            "AND NOT EXISTS(SELECT 1 FROM model_job WHERE result_id=interview_turn.id AND purpose='interview_feedback')",
            (turn_id, session_id)).fetchone()
        if not turn:
            raise InterviewError('请选择本场面试的一条追问')
        question = turn['content']
    target = f'interview-reference:{session_id}:{turn_id or "main"}'
    return {'source_id': target, 'conversation_id': session_id, 'turn_id': turn_id, 'question_id': row['question_id'],
            'question': question, 'question_type': row['question_type'], 'main_question': row['prompt'],
            'source_reference': row['reference_text'], 'source_kind': row['source_kind'], 'category_path': row['category_path'],
            'question_version_id': row['question_version_id'], 'source_url': row['wiki_url']}


def saved_reference(connection, context):
    if not context['turn_id'] and (context['source_reference'] or '').strip():
        return context['source_reference'], context['source_kind'] != 'feishu'
    if context['turn_id']:
        row = connection.execute("SELECT r.response_text FROM model_job j JOIN model_request r ON r.job_id=j.id "
            "WHERE j.result_id=? AND j.purpose='interview_followup' AND j.status='complete'", (context['turn_id'],)).fetchone()
        if row:
            try:
                pair = parse_model_json(row[0])
                if isinstance(pair, dict) and pair.get('question') == context['question'] and isinstance(pair.get('reference_text'), str):
                    return pair['reference_text'], True
            except ModelJSONError:
                pass  # Legacy follow-ups stored plain questions, not question/answer pairs.
    row = connection.execute("SELECT r.response_text FROM model_job j JOIN model_request r ON r.job_id=j.id "
        "WHERE r.module='interview_reference' AND j.status='complete' AND json_extract(r.input_json,'$.source_id')=? ORDER BY j.rowid DESC LIMIT 1",
        (context['source_id'],)).fetchone()
    return (parse_model_json(row[0])['reference_text'], True) if row else (None, False)


def view_reference(connection, session_id, turn_id=None):
    context = reference_context(connection, session_id, turn_id)
    result = _reference_snapshot(connection, context)
    if result['available']:
        with transaction(connection):
            connection.execute('INSERT OR IGNORE INTO question_exposure VALUES (?,?)',
                               (context['question_id'], datetime.now(UTC).isoformat()))
    return result


def _reference_snapshot(connection, context):
    from app.learning.materials import frozen_reference_materials
    from app.learning.reference_corrections import get_correction
    from app.learning.reference_state import verification
    from app.learning.source_links import _valid_feishu_document_url

    materials, assets, ordered_text, gaps = (frozen_reference_materials(connection, context['question_version_id'])
                                            if not context['turn_id'] else ([], False, False, []))
    if not context['turn_id'] and (assets or ordered_text or gaps):
        reference, generated = context['source_reference'], False
    else:
        reference, generated = saved_reference(connection, context)
    text = bool((reference or '').strip()) or ordered_text
    state = ('incomplete' if gaps else 'text_and_materials' if text and assets
             else 'text_only' if text else 'materials_only' if assets else 'absent')
    message = {'materials_only': '仅有参考素材，已记录答案暴露；没有可用于自动评分的参考文字。',
               'incomplete': '参考素材存在缺口，请核对来源或学习备份；不能据此自动评分。',
               'absent': '这道题当时没有保存参考答案。可以显式为原问题补充一份答案。'}.get(state, '')
    can_generate = state == 'absent' and bool(context['turn_id'] or context['source_kind'] != 'feishu')
    if state == 'absent' and not can_generate:
        message = '这道来源原题没有保存参考，请检查飞书原文或学习备份后重新对齐。'
    source_url = context.get('source_url')
    return {'available': state != 'absent', 'reference_state': state, 'can_generate': can_generate,
            'message': message, 'gaps': gaps,
            'source_url': source_url if _valid_feishu_document_url(source_url) else None,
            'question': context['question'], 'reference_text': reference or '', 'model_generated': generated,
            'materials': materials, 'question_id': context['question_id'],
            'question_version_id': context['question_version_id'],
            'reference_correction': get_correction(connection, context['question_version_id']) if not context['turn_id'] else None,
            'reference_verification': verification(connection, context['question_version_id']) if not context['turn_id'] else {'verified': False}}
