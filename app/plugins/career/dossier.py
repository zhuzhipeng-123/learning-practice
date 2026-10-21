"""User-authored claims, retained evidence and immutable target-job versions."""
import json
import re
from datetime import UTC, datetime
from pathlib import PureWindowsPath

from app.core.idempotency import _load_idempotent, _save_idempotent
from app.core.model_budget import MODEL_INPUT_CHAR_LIMIT, input_size, require_input_budget
from app.core.plugin_runtime import require_plugin
from app.learning.reference_corrections import _valid_https_source
from app.plugins.career.errors import CareerConflict, CareerError
from app.plugins.career.profiles import (
    _encoded,
    _observed_profile,
    _text,
    digest,
    read_confirmed_context,
)
from app.storage.ids import new_id
from app.storage.transactions import atomic

CLAIM_FIELDS={'origin','title','claim_text','source_span','contribution','metric_definition','evidence_state','missing_items'}
EVIDENCE_FIELDS={'kind','title','excerpt','locator','url','commit_hash','limitations'}
EVIDENCE_KINDS={'implementation','experiment','test','document','demo','explanation'}
STATES={'needs_evidence','material_provided','user_confirmed'}


def _url(value):
    value=_text(value,2000,blank=True)
    if value and not _valid_https_source(value):
        raise CareerError('来源链接必须是无凭证、可用的HTTPS地址。')
    return value


def _claim_row(row):
    result=dict(row)
    span=result.pop('source_span_json')
    result['source_span']=json.loads(span) if span else None
    return result


def claim_link_metadata(connection,claim_id):
    row=connection.execute('SELECT id,title,resume_version_id,revision,archived,created_at FROM career_claim WHERE id=?',(claim_id,)).fetchone()
    if row is None:raise CareerError('主张不存在，请从求职资料重新选择。')
    return dict(row)


def _claim_values(connection,version_id,values):
    if not isinstance(values,dict) or set(values)!=CLAIM_FIELDS:
        raise CareerError('主张字段无效。')
    context=read_confirmed_context(connection,version_id)
    result={key:_text(values[key],limit,blank=key in {'contribution','metric_definition','missing_items'},strip=key!='claim_text')
            for key,limit in (('title',200),('claim_text',20000),('contribution',4000),('metric_definition',4000),('missing_items',4000))}
    if (not isinstance(values['origin'],str) or values['origin'] not in {'confirmed_text','manual_addendum'} or
            not isinstance(values['evidence_state'],str) or values['evidence_state'] not in STATES):
        raise CareerError('主张来源或证据状态无效。')
    span=values['source_span']
    if values['origin']=='manual_addendum':
        if span is not None:
            raise CareerError('本人补充不能伪装成已确认原文。')
    elif (not isinstance(span,dict) or set(span)!={'start','end','quote'} or
          any(type(span[key]) is not int for key in ('start','end')) or not isinstance(span['quote'],str) or
          not span['quote'].strip() or not 0<=span['start']<span['end']<=len(context['text']) or
          context['text'][span['start']:span['end']]!=span['quote'] or
          not any(item['content_span']['start']<=span['start']<span['end']<=item['content_span']['end'] for item in context['experiences'])):
        raise CareerError('引用须准确对应这一版某段经历的连续正文，不能跨段或引用标题。')
    encoded=_encoded(span) if span else None
    if encoded and len(encoded)>120000:raise CareerError('这段原话的序列化内容过长，请选择更短的连续片段。')
    return {**result,'origin':values['origin'],'evidence_state':values['evidence_state'],'source_span_json':encoded}


def _observed_claim(connection,claim_id,revision,*,allow_archived=False):
    row=connection.execute('SELECT * FROM career_claim WHERE id=?',(claim_id,)).fetchone()
    if type(revision) is not int or row is None or row['revision']!=revision or (row['archived'] and not allow_archived):
        raise CareerConflict('主张已更新或归档，请重读比较；输入保留。')
    return row


def _bump_claim(connection,claim_id,now):
    connection.execute('UPDATE career_claim SET revision=revision+1,updated_at=? WHERE id=?',(now,claim_id))


@atomic
def save_claim(connection,version_id,values,key,*,claim_id=None,expected_revision=None):
    payload={'version_id':version_id,'values':values,'claim_id':claim_id,'expected_revision':expected_revision}
    saved=_load_idempotent(connection,key,'career_claim',payload)
    if saved is not None:return saved
    require_plugin(connection,'career')
    data=_claim_values(connection,version_id,values)
    now=datetime.now(UTC).isoformat()
    if claim_id:
        row=_observed_claim(connection,claim_id,expected_revision)
        if row['resume_version_id']!=version_id:raise CareerConflict('主张不能改绑到其他确认版本。')
        columns=','.join(name+'=?' for name in data)
        connection.execute(f'UPDATE career_claim SET {columns},revision=revision+1,updated_at=? WHERE id=?',(*data.values(),now,claim_id))
    else:
        if expected_revision is not None:raise CareerError('新主张不能携带旧版本。')
        if connection.execute('SELECT count(*) FROM career_claim WHERE resume_version_id=? AND archived=0',(version_id,)).fetchone()[0]>=200:
            raise CareerError('这一版最多200条活动主张，请先归档不再使用的条目。')
        claim_id=new_id('claim')
        columns=','.join(data)
        connection.execute(f'INSERT INTO career_claim(id,resume_version_id,{columns},revision,archived,created_at,updated_at) VALUES(?,?,{",".join("?" for _ in data)},1,0,?,?)',(claim_id,version_id,*data.values(),now,now))
    result={'claim':_claim_row(connection.execute('SELECT * FROM career_claim WHERE id=?',(claim_id,)).fetchone())}
    _save_idempotent(connection,key,'career_claim',payload,result,now)
    return result


@atomic
def archive_claim(connection,claim_id,revision,archived,key):
    payload={'claim_id':claim_id,'expected_revision':revision,'archived':archived}
    saved=_load_idempotent(connection,key,'career_claim_archive',payload)
    if saved is not None:return saved
    require_plugin(connection,'career')
    if type(archived) is not bool:raise CareerError('归档状态无效。')
    row=_observed_claim(connection,claim_id,revision,allow_archived=True)
    if not archived and row['archived'] and connection.execute('SELECT count(*) FROM career_claim WHERE resume_version_id=? AND archived=0',(row['resume_version_id'],)).fetchone()[0]>=200:
        raise CareerError('活动主张已达200条，请先归档其他条目。')
    now=datetime.now(UTC).isoformat()
    connection.execute('UPDATE career_claim SET archived=?,revision=revision+1,updated_at=? WHERE id=?',(int(archived),now,claim_id))
    result={'claim':_claim_row(connection.execute('SELECT * FROM career_claim WHERE id=?',(claim_id,)).fetchone())}
    _save_idempotent(connection,key,'career_claim_archive',payload,result,now)
    return result


def _evidence_values(values):
    if (not isinstance(values,dict) or set(values)!=EVIDENCE_FIELDS or not isinstance(values['kind'],str)
            or values['kind'] not in EVIDENCE_KINDS):
        raise CareerError('证据类型或字段无效。')
    result={key:_text(values[key],limit,blank=key not in {'title','excerpt'},strip=key!='excerpt')
            for key,limit in (('title',200),('excerpt',12000),('locator',1000),('commit_hash',64),('limitations',4000))}
    locator=result['locator']
    if locator and (PureWindowsPath(locator).drive or locator.startswith(('/','\\')) or '\\' in locator or '..' in locator.split('/')):
        raise CareerError('代码定位请用仓库相对路径，不保存机器绝对路径。')
    if result['commit_hash'] and re.fullmatch(r'[0-9a-fA-F]{7,64}',result['commit_hash']) is None:
        raise CareerError('提交标识须为7至64位十六进制hash。')
    return {**result,'kind':values['kind'],'url':_url(values['url'])}


@atomic
def save_evidence(connection,claim_id,revision,values,key,*,replaces_id=None):
    payload={'claim_id':claim_id,'expected_revision':revision,'values':values,'replaces_id':replaces_id}
    saved=_load_idempotent(connection,key,'career_evidence',payload)
    if saved is not None:return saved
    require_plugin(connection,'career')
    _observed_claim(connection,claim_id,revision)
    data=_evidence_values(values)
    if replaces_id:
        old=connection.execute('SELECT claim_id,archived FROM career_claim_evidence WHERE id=?',(replaces_id,)).fetchone()
        if old is None or old['claim_id']!=claim_id or old['archived']:
            raise CareerConflict('待替代材料已变化或属于其他主张，请重读。')
    elif connection.execute('SELECT count(*) FROM career_claim_evidence WHERE claim_id=? AND archived=0',(claim_id,)).fetchone()[0]>=100:
        raise CareerError('每条主张最多100份活动材料，请归档旧材料。')
    now=datetime.now(UTC).isoformat()
    evidence_id=new_id('evidence')
    columns=','.join(data)
    connection.execute(f'INSERT INTO career_claim_evidence(id,claim_id,{columns},replaces_id,archived,created_at) VALUES(?,?,{",".join("?" for _ in data)},?,0,?)',(evidence_id,claim_id,*data.values(),replaces_id,now))
    if replaces_id:connection.execute('UPDATE career_claim_evidence SET archived=1 WHERE id=?',(replaces_id,))
    _bump_claim(connection,claim_id,now)
    result={'evidence':dict(connection.execute('SELECT * FROM career_claim_evidence WHERE id=?',(evidence_id,)).fetchone()),'claim_revision':revision+1}
    _save_idempotent(connection,key,'career_evidence',payload,result,now)
    return result


@atomic
def archive_evidence(connection,evidence_id,revision,archived,key):
    payload={'evidence_id':evidence_id,'expected_claim_revision':revision,'archived':archived}
    saved=_load_idempotent(connection,key,'career_evidence_archive',payload)
    if saved is not None:return saved
    require_plugin(connection,'career')
    row=connection.execute('SELECT * FROM career_claim_evidence WHERE id=?',(evidence_id,)).fetchone()
    if row is None:raise CareerError('材料不存在。')
    _observed_claim(connection,row['claim_id'],revision)
    if type(archived) is not bool:raise CareerError('归档状态无效。')
    if not archived and row['archived'] and connection.execute('SELECT count(*) FROM career_claim_evidence WHERE claim_id=? AND archived=0',(row['claim_id'],)).fetchone()[0]>=100:
        raise CareerError('活动材料已达100份，请先归档其他材料。')
    now=datetime.now(UTC).isoformat()
    connection.execute('UPDATE career_claim_evidence SET archived=? WHERE id=?',(int(archived),evidence_id))
    _bump_claim(connection,row['claim_id'],now)
    result={'evidence_id':evidence_id,'archived':archived,'claim_revision':revision+1}
    _save_idempotent(connection,key,'career_evidence_archive',payload,result,now)
    return result


@atomic
def save_jd(connection,values,revision,key):
    payload={'values':values,'expected_revision':revision}
    saved=_load_idempotent(connection,key,'career_jd',payload)
    if saved is not None:return saved
    require_plugin(connection,'career')
    profile=_observed_profile(connection,revision)
    if not isinstance(values,dict) or set(values)!={'title','organization','source_url','body_text'}:
        raise CareerError('岗位字段无效。')
    data={name:_text(values[name],limit,blank=name=='organization',strip=name!='body_text')
          for name,limit in (('title',200),('organization',200),('body_text',30000))}
    data['source_url']=_url(values['source_url'])
    now=datetime.now(UTC).isoformat()
    identifier=new_id('jd')
    connection.execute('INSERT INTO career_jd_version(id,parent_version_id,title,organization,body_text,source_url,created_at) VALUES(?,?,?,?,?,?,?)',(identifier,profile['current_jd_version_id'],data['title'],data['organization'],data['body_text'],data['source_url'],now))
    connection.execute('UPDATE career_profile SET current_jd_version_id=?,revision=revision+1 WHERE id=1',(identifier,))
    result={'jd':read_jd(connection,identifier),'profile_revision':revision+1}
    _save_idempotent(connection,key,'career_jd',payload,result,now)
    return result


def read_jd(connection,version_id):
    row=connection.execute('SELECT * FROM career_jd_version WHERE id=?',(version_id,)).fetchone()
    if row is None:raise CareerError('岗位版本不存在。')
    result=dict(row)
    result['source_url']=result['source_url'] if _valid_https_source(result['source_url']) else ''
    return result


@atomic
def select_jd(connection,version_id,revision,key):
    payload={'version_id':version_id,'expected_revision':revision}
    saved=_load_idempotent(connection,key,'career_jd_select',payload)
    if saved is not None:return saved
    require_plugin(connection,'career')
    _observed_profile(connection,revision)
    if version_id is not None:read_jd(connection,version_id)
    connection.execute('UPDATE career_profile SET current_jd_version_id=?,revision=revision+1 WHERE id=1',(version_id,))
    result={'version_id':version_id,'profile_revision':revision+1}
    _save_idempotent(connection,key,'career_jd_select',payload,result,datetime.now(UTC).isoformat())
    return result


@atomic
def save_focus(connection,directions,revision,key):
    payload={'directions':directions,'expected_revision':revision}
    saved=_load_idempotent(connection,key,'career_focus',payload)
    if saved is not None:return saved
    require_plugin(connection,'career')
    _observed_profile(connection,revision)
    if not isinstance(directions,list) or len(directions)>10:raise CareerError('最多填写10个训练方向。')
    items=[_text(item,80) for item in directions]
    if len(set(items))!=len(items):raise CareerError('训练方向不能重复。')
    encoded=_encoded(items)
    if len(encoded)>2000:raise CareerError('训练方向的序列化内容过长，请精简文字。')
    connection.execute('UPDATE career_profile SET focus_json=?,revision=revision+1 WHERE id=1',(encoded,))
    result={'directions':items,'profile_revision':revision+1}
    _save_idempotent(connection,key,'career_focus',payload,result,datetime.now(UTC).isoformat())
    return result


def dossier_state(connection,version_id=None,*,page=1,archived=False,jd_page=1):
    profile=connection.execute('SELECT * FROM career_profile WHERE id=1').fetchone()
    version_id=version_id or profile['current_resume_version_id']
    total=connection.execute('SELECT count(*) FROM career_claim WHERE resume_version_id=? AND archived=?',(version_id,int(archived))).fetchone()[0]
    pages=max(1,(total+19)//20);page=min(max(1,page),pages)
    claims=[_claim_row(row) for row in connection.execute('SELECT c.*,(SELECT count(*) FROM career_claim_evidence e WHERE e.claim_id=c.id AND e.archived=0) evidence_count FROM career_claim c WHERE c.resume_version_id=? AND c.archived=? ORDER BY c.created_at,c.id LIMIT 20 OFFSET ?',(version_id,int(archived),(page-1)*20))]
    jd_total=connection.execute('SELECT count(*) FROM career_jd_version').fetchone()[0]
    jd_pages=max(1,(jd_total+19)//20);jd_page=min(max(1,jd_page),jd_pages)
    jobs=[dict(row) for row in connection.execute('SELECT id,title,organization,created_at,parent_version_id FROM career_jd_version ORDER BY rowid DESC LIMIT 20 OFFSET ?',((jd_page-1)*20,))]
    return {'resume_version_id':version_id,'claims':claims,'claim_total':total,'page':page,'page_count':pages,'archived':archived,
            'jd_versions':jobs,'jd_total':jd_total,'jd_page':jd_page,'jd_page_count':jd_pages,'current_jd_version_id':profile['current_jd_version_id'],
            'directions':json.loads(profile['focus_json']),'profile_revision':profile['revision']}


def claim_detail(connection,claim_id,*,page=1,archived=False):
    row=connection.execute('SELECT * FROM career_claim WHERE id=?',(claim_id,)).fetchone()
    if row is None:raise CareerError('主张不存在。')
    total=connection.execute('SELECT count(*) FROM career_claim_evidence WHERE claim_id=? AND archived=?',(claim_id,int(archived))).fetchone()[0]
    pages=max(1,(total+19)//20);page=min(max(1,page),pages)
    evidence=[dict(item) for item in connection.execute('SELECT * FROM career_claim_evidence WHERE claim_id=? AND archived=? ORDER BY created_at,id LIMIT 20 OFFSET ?',(claim_id,int(archived),(page-1)*20))]
    for item in evidence:item['url']=item['url'] if _valid_https_source(item['url']) else ''
    return {'claim':_claim_row(row),'evidence':evidence,'total':total,'page':page,'page_count':pages,'archived':archived}


def read_selected_context(connection,version_id,claim_ids,evidence_ids,jd_version_id=None,*,experience_ids=None):
    """Explicit preview contains selected excerpts only, never the whole resume/PDF."""
    experience_ids=[] if experience_ids is None else experience_ids
    if (not isinstance(claim_ids,list) or not isinstance(experience_ids,list)
            or not 1<=len(claim_ids)+len(experience_ids)<=3
            or any(not isinstance(item,str) for item in claim_ids+experience_ids)
            or len(set(claim_ids+experience_ids))!=len(claim_ids+experience_ids)):
        raise CareerError('请选择1至3条主张或经历。')
    if not isinstance(evidence_ids,list) or len(evidence_ids)>10 or any(not isinstance(item,str) for item in evidence_ids) or len(set(evidence_ids))!=len(evidence_ids):
        raise CareerError('最多选择10份材料，不能重复。')
    version=read_confirmed_context(connection,version_id)
    claims=[]
    for identifier in claim_ids:
        row=connection.execute('SELECT * FROM career_claim WHERE id=? AND resume_version_id=? AND archived=0',(identifier,version_id)).fetchone()
        if row is None:raise CareerConflict('所选主张已归档或属于其他确认版本，请重选。')
        item=_claim_row(row)
        _claim_values(connection,version_id,{key:item[key] for key in CLAIM_FIELDS})
        claims.append({**item,'source_type':'claim'})
    experiences={item['id']:item for item in version['experiences']}
    for identifier in experience_ids:
        if identifier not in experiences:raise CareerConflict('所选经历不属于这一确认版本，请重选。')
        item=experiences[identifier]
        claims.append({'id':identifier,'source_type':'experience','origin':'confirmed_experience',
                       'resume_version_id':version_id,'revision':item['revision'],'title':item['title'],
                       'claim_text':item['content'],'source_span':{**item['content_span'],'quote':item['content']},
                       'experience':item,'evidence_state':'needs_evidence'})
    evidence=[]
    for identifier in evidence_ids:
        row=connection.execute('SELECT * FROM career_claim_evidence WHERE id=? AND archived=0',(identifier,)).fetchone()
        if row is None or row['claim_id'] not in claim_ids:raise CareerConflict('所选材料已归档或不属于本次主张，请重选。')
        item=dict(row)
        _evidence_values({key:item[key] for key in EVIDENCE_FIELDS})
        evidence.append(item)
    context={'resume_version_id':version_id,'resume_text_hash':version['text_hash'],'origin':'本人填写',
             'claims':claims,'evidence':evidence,'jd':read_jd(connection,jd_version_id) if jd_version_id else None}
    require_input_budget(context)
    return {'context':context,'fingerprint':digest(_encoded(context)),
            'input_characters':input_size(context),'input_limit':MODEL_INPUT_CHAR_LIMIT}


def interview_catalog(connection,version_id=None,*,page=1):
    """Bounded selection metadata; explicit selected preview supplies the actual text."""
    state=dossier_state(connection,version_id,page=page)
    version=read_confirmed_context(connection,state['resume_version_id']) if state['resume_version_id'] else None
    versions=[dict(row) for row in connection.execute('SELECT id,confirmed_at FROM resume_version ORDER BY rowid DESC LIMIT 50')]
    if version and version['id'] not in {item['id'] for item in versions}:
        versions.append({'id':version['id'],'confirmed_at':version['confirmed_at']})
    evidence=[]
    for claim in state['claims']:
        evidence.extend(dict(row) for row in connection.execute('SELECT id,claim_id,title,kind FROM career_claim_evidence WHERE claim_id=? AND archived=0 ORDER BY rowid DESC LIMIT 100',(claim['id'],)))
    state['claims']=[{key:item[key] for key in ('id','title','revision','evidence_count')} for item in state['claims']]
    return {**state,'versions':versions,'evidence':evidence,'experiences':[
        {key:item[key] for key in ('id','title','section_label','revision','organization','role','period')}
        for item in version['experiences']] if version else []}
