"""Answer-first continuation with frozen whole-turn windows and request receipts."""
import json
from datetime import UTC, datetime

from app.core.idempotency import _load_idempotent, _save_idempotent
from app.core.llm_config import freeze_request
from app.core.model_budget import (
    MODEL_INPUT_CHAR_LIMIT,
    ModelInputError,
    input_size,
    require_input_budget,
)
from app.core.model_jobs import create_job
from app.core.plugin_runtime import execute_model, require_plugin, runtime_token
from app.plugins.career_interview.errors import CareerInterviewConflict, CareerInterviewError
from app.plugins.career_interview.sessions import session
from app.storage.ids import new_id
from app.storage.transactions import atomic


def bounded_context(connection,value,purpose,revision,job_id):
    total=connection.execute('SELECT count(*) FROM career_interview_turn WHERE session_id=? AND ordinal<=?',(value['id'],revision)).fetchone()[0]
    rows=[dict(row) for row in connection.execute(
        'SELECT id,ordinal,role,content,reply_to_turn_id FROM career_interview_turn WHERE session_id=? AND ordinal<=? ORDER BY ordinal DESC LIMIT 40',
        (value['id'],revision))][::-1]
    if not any(row['role']=='user' for row in rows):raise CareerInterviewError('先保存至少一条回答，再请求追问或反馈。')
    # Start on a complete question/answer pair; only whole earlier pairs may be omitted.
    if rows[0]['role']=='user':rows.pop(0)
    while True:
        omitted=rows[0]['ordinal']-1
        context={'session_id':value['id'],'request_job_id':job_id,'conversation_revision':revision,
            'materials':value['context']['materials'],'direction':value['context']['direction'],'turns':rows,
            'context_window':{'total_turns':total,'included_first_ordinal':rows[0]['ordinal'],
                'included_last_ordinal':rows[-1]['ordinal'],'omitted_turns':omitted,
                'omitted_ordinal_range':[1,omitted] if omitted else None,
                'unanswered_assistant_ids':[rows[-1]['id']] if rows[-1]['role']=='assistant' else []},
            'knowledge_candidates':{'topic_ids':[],'question_ids':[]}}
        if input_size(context)<=MODEL_INPUT_CHAR_LIMIT:return context
        # Keep the latest answer together with its question, plus any later unanswered question.
        required=3 if rows[-1]['role']=='assistant' else 2
        if len(rows)<=required:
            raise ModelInputError('回答已保存，但冻结资料与最新完整问答超过120000字符，未创建模型请求。请新建面试并减少所选资料；原会话与回答保持可读。')
        rows=rows[2:]


@atomic
def prepare_request(connection,identifier,purpose,expected_revision,conversation_revision,key):
    if purpose not in {'career_followup','career_feedback'}:raise CareerInterviewError('项目面试模型动作无效。')
    payload={'session_id':identifier,'purpose':purpose,'expected_revision':expected_revision,'conversation_revision':conversation_revision}
    saved=_load_idempotent(connection,key,'career_interview_model',payload)
    if saved is not None:return saved
    require_plugin(connection,'career_interview')
    value=session(connection,identifier)
    if type(expected_revision) is not int or expected_revision!=value['revision']:
        raise CareerInterviewConflict('面试已更新，请重读当前轮次；回答保持已保存。')
    turns=connection.execute('SELECT count(*) FROM career_interview_turn WHERE session_id=?',(identifier,)).fetchone()[0]
    revision=turns if conversation_revision is None else conversation_revision
    if type(revision) is not int or not 2<=revision<=turns:raise CareerInterviewError('请选择已有回答的对话范围。')
    if purpose=='career_followup' and (value['status']!='active' or revision!=value['revision'] or revision%2!=0):
        raise CareerInterviewConflict('当前没有等待追问的已保存回答，未发出模型请求。')
    job_id=new_id('job');context=bounded_context(connection,value,purpose,revision,job_id)
    require_input_budget(context)
    now=datetime.now(UTC).isoformat()
    create_job(connection,job_id,purpose+':'+key,purpose,now)
    freeze_request(connection,job_id,purpose,context)
    result={'session_id':identifier,'job_id':job_id,'purpose':purpose,'conversation_revision':revision}
    _save_idempotent(connection,key,'career_interview_model',payload,result,now)
    return result


def run_request(connection,identifier,purpose,expected_revision,conversation_revision,key,client=None):
    owner=runtime_token(connection);require_plugin(connection,'career_interview')
    prepared=prepare_request(connection,identifier,purpose,expected_revision,conversation_revision,key)
    job=connection.execute('SELECT status FROM model_job WHERE id=?',(prepared['job_id'],)).fetchone()
    if purpose=='career_followup' and job['status']!='complete':
        value=session(connection,identifier)
        if value['status']!='active' or value['revision']!=prepared['conversation_revision']:
            raise CareerInterviewConflict('轮次已经更新或面试已结束，旧追问未再派发；回答保持已保存。')
    return execute_model(connection,purpose,identifier,key,client,expected_revision=prepared['conversation_revision'],expected_runtime=owner)


def read_feedback(connection,identifier,feedback_id,*,include_content=False):
    row=connection.execute('SELECT * FROM career_interview_feedback WHERE id=? AND session_id=?',(feedback_id,identifier)).fetchone()
    if row is None:raise CareerInterviewError('这份反馈不存在。')
    result={key:row[key] for key in ('id','session_id','conversation_revision','created_at')}
    if include_content:
        result['payload']=json.loads(row['payload_json'])
        request=json.loads(connection.execute('SELECT input_json FROM model_request WHERE job_id=?',(row['model_job_id'],)).fetchone()[0])
        result['context_window']=request['context_window']
        result['turn_ordinals']={turn['id']:turn['ordinal'] for turn in request['turns']}
    return result


def feedback_link_metadata(connection,identifier,feedback_id,observation_index):
    """Validate the actual observation while exposing no answer, quote or commentary."""
    row=connection.execute('SELECT * FROM career_interview_feedback WHERE id=? AND session_id=?',(feedback_id,identifier)).fetchone()
    if row is None:raise CareerInterviewError('反馈不存在，请从原面试记录重新选择。')
    observations=json.loads(row['payload_json'])['observations']
    if type(observation_index) is not int or not 0<=observation_index<len(observations):
        raise CareerInterviewError('请选择实际存在的反馈观察项。')
    return {'id':row['id'],'session_id':row['session_id'],'revision':row['conversation_revision'],
            'observation_index':observation_index,'kind':observations[observation_index]['kind'],
            'title':'第'+str(row['conversation_revision'])+'次更新的反馈 · 观察'+str(observation_index+1),
            'created_at':row['created_at'],'archived':False}
