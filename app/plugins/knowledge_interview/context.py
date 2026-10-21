from app.core.model_jobs import ModelJobError
from app.learning.dialogue_evidence import unanswered_questions


def interview_context(connection, session_id, module):
    from app.learning.interview_conversation import (
        bounded_dialogue,
        conversation_turns,
        learning_context,
    )
    row = connection.execute("SELECT s.*,v.prompt,v.reference_text,q.question_type,q.source_kind FROM interview_session s "
                             "JOIN question_version v ON v.id=s.question_version_id JOIN question q ON q.id=v.question_id WHERE s.id=?", (session_id,)).fetchone()
    if row is None or (module == "interview_followup" and row["status"] != "active"):
        raise ModelJobError("没有可继续的面试会话")
    turns = conversation_turns(connection, session_id)
    if not any(turn["role"] == "user" for turn in turns):
        raise ModelJobError("请先保存回答，再生成追问或总结")
    if module == "interview_followup" and turns[-1]["role"] != "user":
        raise ModelJobError("请先回答当前追问")
    compact, window = bounded_dialogue(turns)
    return {"session_id": session_id, "question": row["prompt"][:4000], "question_version_id": row['question_version_id'], "turns": compact,
            'conversation_revision': turns[-1]['id'], 'context_window': window,
            **({'feedback_format': 'evidence_v1'} if module == 'interview_feedback' else {}),
            'prior_questions': [turn['content'][:300] for turn in turns[:-24] if turn['role'] == 'assistant'][-32:],
            **({'learning_context': learning_context(connection)} if module == 'interview_followup' else {}),
            'unanswered_question_ids': unanswered_questions(turns),
            'question_type': row['question_type'],
            'job_focus': (connection.execute('SELECT job_focus FROM interview_setup WHERE session_id=?', (session_id,)).fetchone() or [''])[0],
            "reference": (row["reference_text"] or '')[:8000] if module == "interview_feedback" and row['source_kind'] == 'feishu' else None}
