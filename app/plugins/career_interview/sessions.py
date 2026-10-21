"""Frozen project sessions, append-only answers and protected explicit reads."""
import hashlib
import json
from datetime import UTC, datetime

from app.core.idempotency import _load_idempotent, _save_idempotent
from app.core.llm_config import freeze_request
from app.core.model_budget import MODEL_INPUT_CHAR_LIMIT, input_size, require_input_budget
from app.core.model_jobs import create_job
from app.core.plugin_runtime import execute_model, require_plugin, runtime_token
from app.plugins.career_interview.errors import (
    CareerInterviewConflict,
    CareerInterviewError,
    supported_text,
)
from app.storage.ids import new_id
from app.storage.transactions import atomic


def encoded(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'))


def digest(value):
    return hashlib.sha256(encoded(value).encode()).hexdigest()


def session(connection,identifier):
    row=connection.execute('SELECT * FROM career_interview_session WHERE id=?',(identifier,)).fetchone()
    if row is None:raise CareerInterviewError('项目面试不存在。')
    value=dict(row)
    value['context']=json.loads(value.pop('context_json'))
    if digest(value['context'])!=value['context_hash']:
        raise CareerInterviewConflict('保存的面试资料校验失败，未派发模型。')
    return value


def observed(connection,identifier,revision):
    value=session(connection,identifier)
    if type(revision) is not int or value['revision']!=revision:
        raise CareerInterviewConflict('面试已在另一页面更新，请重读当前轮次；你的草稿保留。')
    return value


def model_context(value,job_id):
    return {'session_id':value['id'],'request_job_id':job_id,'conversation_revision':0,
            'materials':value['context']['materials'],'direction':value['context']['direction'],
            'turns':[],'context_window':{'omitted_turns':0}}


def _preparation_values(selection,direction):
    if not supported_text(direction) or len(direction)>1000:
        raise CareerInterviewError('本轮关注点最多1000字符，不能包含无效Unicode或NUL字符。')
    if not isinstance(selection,dict):raise CareerInterviewError('所选资料格式无效。')
    for field in ('resume_version_id','jd_version_id'):
        value=selection.get(field)
        if value is None and field=='jd_version_id':continue
        if not supported_text(value) or not 1<=len(value)<=200:raise CareerInterviewError('资料标识无效，请重新选择。')
    for field in ('experience_ids','claim_ids','evidence_ids'):
        values=selection.get(field,[])
        if not isinstance(values,list) or any(not supported_text(item) or not 1<=len(item)<=200 for item in values):
            raise CareerInterviewError('资料标识无效，请重新选择。')


def preview(connection,career,selection,direction=''):
    _preparation_values(selection,direction)
    selected=career.read_selected_context(connection,selection['resume_version_id'],selection.get('claim_ids',[]),
        selection.get('evidence_ids',[]),selection.get('jd_version_id'),experience_ids=selection.get('experience_ids',[]))
    context={'materials':selected['context'],'direction':direction.strip()}
    # IDs have the same length as the eventual IDs, so the preview budget includes the full model envelope.
    request=model_context({'id':'career_session_'+'0'*32,'context':context},'job_'+'0'*32)
    require_input_budget(request)
    if len(encoded(context))>MODEL_INPUT_CHAR_LIMIT:raise CareerInterviewError('所选资料超出存储预算，请减少选择。')
    return {'context':context,'fingerprint':digest(context),'input_characters':input_size(request),'input_limit':MODEL_INPUT_CHAR_LIMIT}


@atomic
def start(connection,career,selection,direction,fingerprint,key):
    _preparation_values(selection,direction)
    if not supported_text(fingerprint) or len(fingerprint)!=64 or any(item not in '0123456789abcdef' for item in fingerprint):
        raise CareerInterviewError('预览标识无效，请重新预览。')
    payload={'selection':selection,'direction':direction,'fingerprint':fingerprint}
    saved=_load_idempotent(connection,key,'career_interview_start',payload)
    if saved is not None:return saved
    require_plugin(connection,'career_interview')
    checked=preview(connection,career,selection,direction)
    if checked['fingerprint']!=fingerprint:raise CareerInterviewConflict('预览资料已变化，请重新预览再开始。')
    identifier=new_id('career_session');job_id=new_id('job');now=datetime.now(UTC).isoformat()
    value={'id':identifier,'context':checked['context']}
    create_job(connection,job_id,'career_opening:'+key,'career_opening',now)
    freeze_request(connection,job_id,'career_opening',model_context(value,job_id))
    connection.execute("INSERT INTO career_interview_session VALUES(?,?,?,?,?,'preparing',0,?,?,NULL)",
        (identifier,selection['resume_version_id'],selection.get('jd_version_id'),encoded(value['context']),checked['fingerprint'],job_id,now))
    result={'session_id':identifier,'job_id':job_id,'status':'preparing','revision':0,'url':'/career/interviews/'+identifier}
    _save_idempotent(connection,key,'career_interview_start',payload,result,now)
    return result


def run_opening(connection,identifier,client=None):
    owner_token=runtime_token(connection)
    require_plugin(connection,'career_interview')
    value=session(connection,identifier)
    job=connection.execute('SELECT status,business_key FROM model_job WHERE id=?',(value['opening_job_id'],)).fetchone()
    if job['status']!='complete' and (value['status']!='preparing' or value['revision']!=0):
        raise CareerInterviewConflict('面试已经结束或已有首问，未派发新的请求。')
    return execute_model(connection,'career_opening',identifier,job['business_key'].removeprefix('career_opening:'),client,
                         expected_revision=0,expected_runtime=owner_token)


@atomic
def answer(connection,identifier,revision,reply_to,text,key):
    if not supported_text(text) or not 1<=len(text.strip())<=20000 or len(text)>20000:
        raise CareerInterviewError('回答须为1至20000字符，不能包含无效Unicode或NUL字符。')
    if not supported_text(reply_to) or not 1<=len(reply_to)<=200:raise CareerInterviewError('当前问题标识无效，请重新读取。')
    payload={'session_id':identifier,'expected_revision':revision,'reply_to_turn_id':reply_to,'content':text}
    saved=_load_idempotent(connection,key,'career_interview_answer',payload)
    if saved is not None:return saved
    require_plugin(connection,'career_interview')
    value=observed(connection,identifier,revision)
    if value['status']!='active':raise CareerInterviewConflict('这场面试尚未开始或已经结束，原文保留。')
    last=connection.execute('SELECT * FROM career_interview_turn WHERE session_id=? ORDER BY ordinal DESC LIMIT 1',(identifier,)).fetchone()
    if last is None or last['role']!='assistant' or last['id']!=reply_to:
        raise CareerInterviewConflict('这一问已经回答或不再是当前问题，请重读轮次。')
    turn_id=new_id('career_turn');now=datetime.now(UTC).isoformat()
    connection.execute("INSERT INTO career_interview_turn VALUES(?,?,?,'user',?,NULL,?,NULL,?)",
                       (turn_id,identifier,last['ordinal']+1,text,reply_to,now))
    connection.execute('UPDATE career_interview_session SET revision=revision+1 WHERE id=?',(identifier,))
    result={'session_id':identifier,'turn_id':turn_id,'revision':revision+1,'saved':True,'message':'回答已保存。'}
    _save_idempotent(connection,key,'career_interview_answer',payload,result,now)
    return result


@atomic
def end(connection,identifier,revision,key):
    payload={'session_id':identifier,'expected_revision':revision}
    saved=_load_idempotent(connection,key,'career_interview_end',payload)
    if saved is not None:return saved
    require_plugin(connection,'career_interview')
    value=observed(connection,identifier,revision)
    if value['status']=='ended':raise CareerInterviewConflict('面试已结束，请重读记录。')
    now=datetime.now(UTC).isoformat()
    connection.execute("UPDATE career_interview_session SET status='ended',revision=revision+1,ended_at=? WHERE id=?",(now,identifier))
    result={'session_id':identifier,'status':'ended','revision':revision+1}
    _save_idempotent(connection,key,'career_interview_end',payload,result,now)
    return result


def status(connection,identifier,*,feedback_page=1):
    value=session(connection,identifier)
    turns=[dict(row) for row in connection.execute('SELECT id,ordinal,role,length(content) characters,created_at FROM career_interview_turn WHERE session_id=? ORDER BY ordinal DESC LIMIT 20',(identifier,))]
    latest=connection.execute('SELECT id,role,content FROM career_interview_turn WHERE session_id=? ORDER BY ordinal DESC LIMIT 1',(identifier,)).fetchone()
    job=dict(connection.execute('SELECT id,status,error,next_retry_at FROM model_job WHERE id=?',(value['opening_job_id'],)).fetchone())
    feedback_total=connection.execute('SELECT count(*) FROM career_interview_feedback WHERE session_id=?',(identifier,)).fetchone()[0]
    feedback_pages=max(1,(feedback_total+19)//20);feedback_page=min(max(1,feedback_page),feedback_pages)
    return {key:value[key] for key in ('id','status','revision','created_at','ended_at','context_hash')} | {
        'opening_job':job,'turns':list(reversed(turns)),
        'current_question':{'id':latest['id'],'content':latest['content']} if latest and latest['role']=='assistant' else None,
        'awaiting_followup':bool(latest and latest['role']=='user'),
        'feedbacks':[dict(row) for row in connection.execute('SELECT id,conversation_revision,created_at FROM career_interview_feedback WHERE session_id=? ORDER BY rowid DESC LIMIT 20 OFFSET ?',(identifier,(feedback_page-1)*20))],
        'feedback_page':feedback_page,'feedback_page_count':feedback_pages,'feedback_total':feedback_total,
        'title':' / '.join(item['title'] for item in value['context']['materials']['claims'])}


def list_sessions(connection,*,page=1):
    total=connection.execute('SELECT count(*) FROM career_interview_session').fetchone()[0]
    pages=max(1,(total+19)//20);page=min(max(1,page),pages)
    rows=[]
    for item in connection.execute('SELECT id,status,revision,created_at FROM career_interview_session ORDER BY rowid DESC LIMIT 20 OFFSET ?',((page-1)*20,)):
        rows.append(dict(item))
    return {'sessions':rows,'page':page,'page_count':pages,'total':total}


@atomic
def reveal(connection,identifier,revision,kind,key,*,page=1,feedback_id=None):
    payload={'session_id':identifier,'expected_revision':revision,'kind':kind,'page':page}
    if kind=='feedback':payload['feedback_id']=feedback_id
    elif feedback_id is not None:raise CareerInterviewError('反馈标识仅用于查看反馈。')
    saved=_load_idempotent(connection,key,'career_interview_reveal',payload)
    if saved is not None:return saved
    require_plugin(connection,'career_interview')
    value=observed(connection,identifier,revision)
    if kind=='feedback':
        from app.plugins.career_interview.continuation import read_feedback
        result={'feedback':read_feedback(connection,identifier,feedback_id,include_content=True),'notice':'模型判断需逐条核对，不代表经历已证实或知识练习通过。'}
    elif kind=='materials':result={'context':value['context'],'context_hash':value['context_hash']}
    elif kind=='dialogue':
        total=connection.execute('SELECT count(*) FROM career_interview_turn WHERE session_id=?',(identifier,)).fetchone()[0]
        pages=max(1,(total+19)//20);page=min(max(1,page),pages)
        result={'turns':[dict(row) for row in connection.execute('SELECT id,ordinal,role,content,reply_to_turn_id,created_at FROM career_interview_turn WHERE session_id=? ORDER BY ordinal LIMIT 20 OFFSET ?',(identifier,(page-1)*20))],
                'page':page,'page_count':pages,'total':total}
    elif kind=='checkpoints':
        result={'notice':'核查要点，不是个人经历标准答案','questions':[
            {'turn_id':row['id'],'question':json.loads(row['question_json'])} for row in connection.execute(
                "SELECT id,question_json FROM career_interview_turn WHERE session_id=? AND role='assistant' ORDER BY ordinal DESC LIMIT 20",(identifier,))]}
    else:raise CareerInterviewError('读取类型无效。')
    now=datetime.now(UTC).isoformat()
    if kind=='feedback':
        from app.learning.career_links import expose_feedback_links
        result.update(expose_feedback_links(connection,feedback_id,now))
    result={'session_id':identifier,'revision':revision,**result}
    _save_idempotent(connection,key,'career_interview_reveal',payload,result,now)
    return result
