"""Public resident command for explicit reading of explanation-bearing material."""
from app.storage.transactions import atomic


@atomic
def expose_questions(connection, question_ids, happened_at):
    ids = sorted(set(question_ids))
    for question_id in ids:
        if not connection.execute('SELECT 1 FROM question WHERE id=?', (question_id,)).fetchone():
            raise ValueError('曝光题目不存在')
    connection.executemany('INSERT OR IGNORE INTO question_exposure VALUES (?,?)',
                           [(question_id, happened_at) for question_id in ids])
    return ids
