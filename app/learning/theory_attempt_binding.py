"""Bind the exact wording once, using the parent attempt's transaction."""
import json

GUIDED_SUBMISSION = object()


class TheoryBindingConflict(ValueError):
    def __init__(self, message, presentation=None):
        super().__init__(message)
        self.presentation = presentation


def _existing_binding(connection, attempt_id, presentation, design_id, output_hash):
    row = connection.execute(
        'SELECT presentation,design_id,output_hash FROM theory_attempt_state WHERE attempt_id=?',
        (attempt_id,),
    ).fetchone()
    actual = row['presentation'] if row else 'original'
    if actual != presentation:
        raise TheoryBindingConflict('这次作答已固定问法，请按已选择的问法继续', actual)
    if actual == 'guided' and (row['design_id'], row['output_hash']) != (design_id, output_hash):
        raise TheoryBindingConflict('这次作答已绑定不同的题目快照，请刷新后继续', actual)
    if design_id is not None:
        expected = row['design_id'] if row else connection.execute(
            'SELECT d.id FROM attempt a JOIN theory_task_design d ON d.task_id=a.task_id WHERE a.id=?',
            (attempt_id,),
        ).fetchone()
        if not row and expected is not None:
            expected = expected[0]
        if expected != design_id:
            raise TheoryBindingConflict('这次作答已绑定不同的题目快照，请刷新后继续', actual)


def design_for_attempt(connection, task, presentation, design_id, output_hash, existing_id=None):
    if presentation not in {'original', 'guided'} or (presentation == 'original' and output_hash is not None):
        raise TheoryBindingConflict('请选择有效的作答方式')
    if existing_id is not None:
        return _existing_binding(connection, existing_id, presentation, design_id, output_hash)
    row = connection.execute(
        'SELECT id,question_version_id,status,output_hash,public_json FROM theory_task_design WHERE task_id=?',
        (task['id'],),
    ).fetchone()
    if design_id is not None and (not row or row['id'] != design_id):
        raise TheoryBindingConflict('整理任务已变化，请刷新题目')
    if presentation == 'guided':
        if task['status'] not in {'pending', 'in_progress'}:
            raise TheoryBindingConflict('这次练习已无法开始，请刷新题目')
        if not row or row['status'] != 'ready' or not design_id or not output_hash or row['output_hash'] != output_hash:
            raise TheoryBindingConflict('整理问法尚未就绪或已变化，请刷新后选择')
        if connection.execute("SELECT 1 FROM interview_session WHERE task_id=? AND status='active'",
                              (task['id'],)).fetchone():
            raise TheoryBindingConflict('本题有正在进行的面试，请先继续原会话')
    if row and row['question_version_id'] != task['question_version_id']:
        raise TheoryBindingConflict('整理问法与原题版本不一致，请刷新题目')
    return row


def bind_new_attempt(connection, attempt_id, presentation, design, started_at):
    if design is None:
        return
    answers, output_hash = [], None
    if presentation == 'guided':
        output_hash = design['output_hash']
        answers = [
            {'part_key': part['key'], 'state': 'unanswered', 'answer_text': ''}
            for part in json.loads(design['public_json'])['parts']
        ]
    connection.execute(
        'INSERT INTO theory_attempt_state(attempt_id,design_id,presentation,output_hash,answers_json,updated_at) '
        'VALUES (?,?,?,?,?,?)',
        (attempt_id, design['id'], presentation, output_hash, json.dumps(answers, ensure_ascii=False), started_at),
    )


def require_submission_binding(connection, attempt_id, request_key, proof):
    row = connection.execute(
        'SELECT presentation,finalized_at,submission_key FROM theory_attempt_state WHERE attempt_id=?',
        (attempt_id,),
    ).fetchone()
    guided = row and row['presentation'] == 'guided'
    if guided and (proof is not GUIDED_SUBMISSION or not row['finalized_at'] or row['submission_key'] != request_key):
        raise TheoryBindingConflict('这题已开始分题作答，请回到分题页面保存整题', 'guided')
    if not guided and proof is not None:
        raise TheoryBindingConflict('找不到与本次提交匹配的分题快照')
