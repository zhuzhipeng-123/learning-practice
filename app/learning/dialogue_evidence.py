"""Pure evidence projection shared by interview and daily reflection."""

def unanswered_questions(turns):
    answered_sessions, unanswered = set(), []
    for turn in reversed(turns):
        session = turn.get('session_id', '')
        if turn['role'] == 'user':
            answered_sessions.add(session)
        elif session not in answered_sessions:
            unanswered.append(turn['id'])
    return list(reversed(unanswered))
