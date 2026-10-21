from fastapi import HTTPException

from app.learning.learning_clock import local_today


def require_today_plan(database, plan_id):
    row = database.execute('SELECT plan_date FROM daily_plan WHERE id=?', (plan_id,)).fetchone()
    if not row or row[0] != local_today().isoformat():
        raise HTTPException(409, '这个计划不属于今天，请返回今天再安排；历史记录会保留')
