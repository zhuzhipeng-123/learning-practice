"""Synthetic persisted designs for resident practice and evaluation tests."""
import json
from types import SimpleNamespace

from app.core.model_jobs import create_job
from app.learning.learning_clock import local_today
from app.learning.theory_design_contract import design_output_hash
from app.plugins.today.tasks import create_daily_plan
from tests.learning_fixtures import NOW, pool

DESIGN_ID = 'fixture-design'


def prepared_design(database, *, day=None, coverage='full'):
    source_drafts = pool(database, 2, 'theory')
    tasks = create_daily_plan(database, day or local_today(), 0, 2, {}, 'guided-fixture')['tasks']
    task, other = (row['id'] for row in tasks)
    digest = store_design(database, task, coverage=coverage, design_id=DESIGN_ID)
    database.commit()
    return task, other, digest, source_drafts


def store_design(database, task, *, coverage='full', design_id=None):
    design_id = design_id or 'fixture-design-' + task
    job_id = 'job-' + design_id
    version = database.execute('SELECT question_version_id FROM task WHERE id=?', (task,)).fetchone()[0]
    public = {'format_version': 1, 'scope_note': '', 'shared_context': '共享背景',
              'parts': [{'key': 'p1', 'question': '第一个小问'}, {'key': 'p2', 'question': '第二个小问'}]}
    if coverage == 'partial':
        public['scope_note'] = '只练习部分考点'
    private = {'parts': [
        {'key': 'p1', 'explanation': '私有讲解', 'clarification': '纯题意澄清',
         'hint': '私有提示', 'clarification_safe': True},
        {'key': 'p2', 'explanation': '第二问私有讲解', 'clarification': '含有线索',
         'hint': '第二问私有提示', 'clarification_safe': False},
    ]}
    digest = design_output_hash(public, private, coverage)
    stamp = NOW.isoformat()
    create_job(database, job_id, job_id, 'theory_question_design', stamp)
    database.execute(
        "INSERT INTO theory_task_design (id,task_id,question_version_id,status,generation_job_id,public_json,"
        "private_json,coverage_status,output_hash,created_at,updated_at) "
        "VALUES (?,?,?,'ready',?,?,?,?,?,?,?)",
        (design_id, task, version, job_id, json.dumps(public), json.dumps(private), coverage, digest, stamp, stamp),
    )
    return digest


def evaluation_response(verdict='aligned', *, states=('answered', 'answered'), reference_status='sufficient'):
    parts = [{'part_key': f'p{index}', 'answer_state': state, 'verdict':
              'unable_to_assess' if reference_status != 'sufficient' or state != 'answered' else
              'needs_review' if verdict == 'needs_review' and index == 1 else 'aligned',
              'feedback': f'第 {index} 项反馈', 'evidence_refs': []} for index, state in enumerate(states, 1)]
    return {'reference_status': reference_status, 'verdict': verdict, 'covered_points': [], 'missing_points': [],
            'errors': [], 'brief_feedback': '反馈正文', 'evidence_refs': [], 'parts': parts}


def evaluation_model(payload, captured=None, on_call=None):
    def complete(messages, max_tokens):
        if captured is not None:
            captured.append(messages)
        if on_call is not None:
            on_call()
        return SimpleNamespace(content=json.dumps(payload, ensure_ascii=False), model='local-evaluator')
    return SimpleNamespace(complete=complete)
