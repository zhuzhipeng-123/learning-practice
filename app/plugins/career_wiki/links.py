"""Bridge-owned writes validate source and target through their declared public capabilities."""
import hashlib
import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime

from app.core.idempotency import IdempotencyConflictError, _load_idempotent, _save_idempotent
from app.core.plugin_runtime import require_plugin
from app.storage.ids import new_id
from app.storage.transactions import transaction


class LinkError(ValueError):
    """Invalid bounded link selection."""


def _identifier(value):
    if not isinstance(value,str) or not value or len(value)>200 or chr(0) in value:
        raise ValueError('关联标识无效，请重新选择。')
    try:value.encode('utf-8')
    except UnicodeEncodeError as error:raise ValueError('关联标识包含无效字符。') from error
    return value


def fingerprint(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=True).encode()).hexdigest()


def _selection(source,target):
    if not isinstance(source,dict) or not isinstance(target,dict):raise LinkError('请选择一个来源和一个目标。')
    if set(source)=={'claim_id'}:_identifier(source['claim_id'])
    elif set(source)=={'session_id','feedback_id','observation_index'}:
        _identifier(source['session_id']);_identifier(source['feedback_id'])
        if type(source['observation_index']) is not int or not 0<=source['observation_index']<6:
            raise LinkError('请选择实际存在的反馈观察项。')
    else:raise LinkError('来源恰好是一个主张，或一份反馈的实际观察项。')
    if set(target) not in ({'topic_id'},{'question_id'}):raise LinkError('请选择一个主题或一道已有题。')
    _identifier(next(iter(target.values())))


@dataclass(frozen=True)
class Links:
    career: object
    interview: object
    wiki: object

    def source(self,connection,selection,*,allow_archived=False):
        if not isinstance(selection,dict):raise LinkError('请选择主张或一条反馈观察项。')
        if set(selection)=={'claim_id'}:
            claim=self.career.claim_link_metadata(connection,_identifier(selection['claim_id']))
            if claim['archived'] and not allow_archived:raise IdempotencyConflictError('主张已归档，请重新选择。')
            return {'claim_id':claim['id'],'feedback_id':None,'observation_index':None,
                'source_key':'claim:'+claim['id'],'source_title':claim['title'],
                'source_revision':claim['revision'],'source_session_id':None,
                'source_resume_version_id':claim['resume_version_id'],'source_created_at':claim['created_at']}
        if set(selection)=={'session_id','feedback_id','observation_index'}:
            if type(selection['observation_index']) is not int:raise ValueError('请选择实际存在的反馈观察项。')
            value=self.interview.feedback_link_metadata(connection,_identifier(selection['session_id']),
                _identifier(selection['feedback_id']),selection['observation_index'])
            return {'claim_id':None,'feedback_id':value['id'],'observation_index':value['observation_index'],
                'source_key':'feedback:'+value['id']+':'+str(value['observation_index']),
                'source_title':value['title'],'source_revision':value['revision'],
                'source_session_id':value['session_id'],'source_resume_version_id':None,'source_created_at':value['created_at']}
        raise ValueError('来源恰好是一个主张，或一份反馈的实际观察项。')

    def target(self,connection,selection):
        if not isinstance(selection,dict):raise LinkError('请选择一个主题或题目。')
        if set(selection)=={'topic_id'}:
            value=self.wiki.link_target(connection,_identifier(selection['topic_id']))
            if value['archived']:raise IdempotencyConflictError('主题已归档，请重新选择。')
            return {'topic_id':value['id'],'question_id':None,'target_key':'topic:'+value['id'],
                'target_title':value['title'],'target_version':str(value['version'])}
        if set(selection)=={'question_id'}:
            value=self.wiki.question_metadata(connection,_identifier(selection['question_id']))
            return {'topic_id':None,'question_id':value['id'],'target_key':'question:'+value['id'],
                'target_title':value['prompt'][:500],'target_version':value['current_version_id']}
        raise ValueError('目标恰好是一个主题或一道已有题。')

    def preview(self,connection,source,target):
        # An explicit POST can call this inside a writer transaction; GET never freezes a receipt.
        _selection(source,target)
        if not connection.in_transaction:
            connection.execute('BEGIN')
            try:return self.preview(connection,source,target)
            finally:connection.rollback()
        value={**self.source(connection,source),**self.target(connection,target)}
        return {'selection':{'source':source,'target':target},'metadata':value,'fingerprint':fingerprint(value)}

    def adopt(self,connection,source,target,observed,key):
        with transaction(connection):
            return self._adopt(connection,source,target,observed,key)

    def _adopt(self,connection,source,target,observed,key):
        _selection(source,target)
        if not isinstance(observed,str) or not re.fullmatch('[a-f0-9]{64}',observed):raise LinkError('请先核对当前关联预览。')
        payload={'source':source,'target':target,'fingerprint':observed}
        saved=_load_idempotent(connection,key,'career_knowledge_link',payload)
        if saved is not None:return saved
        require_plugin(connection,'career_wiki')
        value=self.preview(connection,source,target)
        if value['fingerprint']!=observed:raise IdempotencyConflictError('来源或目标已更新，请重读预览；选择保留。')
        data=value['metadata']
        row=connection.execute('SELECT * FROM career_knowledge_link WHERE source_key=? AND target_key=?',
            (data['source_key'],data['target_key'])).fetchone()
        if row and row['archived']:raise IdempotencyConflictError('这条历史关联已归档，请在历史列表明确恢复。')
        now=datetime.now(UTC).isoformat()
        if row is None:
            if connection.execute('SELECT count(*) FROM career_knowledge_link WHERE source_key=? AND archived=0',(data['source_key'],)).fetchone()[0]>=200:
                raise ValueError('这一来源已有200条活动关联，请先归档不再需要的关联。')
            identifier=new_id('career_link');columns=','.join(data)
            connection.execute(f'INSERT INTO career_knowledge_link(id,{columns},revision,archived,created_at,updated_at) VALUES(?,{",".join("?" for _ in data)},1,0,?,?)',
                (identifier,*data.values(),now,now))
            row=connection.execute('SELECT * FROM career_knowledge_link WHERE id=?',(identifier,)).fetchone()
        result={'link':dict(row)}
        _save_idempotent(connection,key,'career_knowledge_link',payload,result,now)
        return result

    def archive(self,connection,identifier,revision,archived,key):
        with transaction(connection):
            return self._archive(connection,identifier,revision,archived,key)

    def _archive(self,connection,identifier,revision,archived,key):
        _identifier(identifier)
        payload={'id':identifier,'expected_revision':revision,'archived':archived}
        saved=_load_idempotent(connection,key,'career_knowledge_link_archive',payload)
        if saved is not None:return saved
        require_plugin(connection,'career_wiki')
        row=connection.execute('SELECT * FROM career_knowledge_link WHERE id=?',(_identifier(identifier),)).fetchone()
        if row is None or type(revision) is not int or row['revision']!=revision:
            raise IdempotencyConflictError('关联已更新，请重读列表；原选择保留。')
        if type(archived) is not bool:raise ValueError('归档状态无效。')
        if not archived:
            source={'claim_id':row['claim_id']} if row['claim_id'] else {'session_id':row['source_session_id'],'feedback_id':row['feedback_id'],'observation_index':row['observation_index']}
            target={'topic_id':row['topic_id']} if row['topic_id'] else {'question_id':row['question_id']}
            self.preview(connection,source,target)
            if row['archived'] and connection.execute('SELECT count(*) FROM career_knowledge_link WHERE source_key=? AND archived=0',(row['source_key'],)).fetchone()[0]>=200:
                raise ValueError('这一来源已有200条活动关联，请先归档其他关联。')
        now=datetime.now(UTC).isoformat()
        connection.execute('UPDATE career_knowledge_link SET archived=?,revision=revision+1,updated_at=? WHERE id=?',(int(archived),now,identifier))
        result={'link':dict(connection.execute('SELECT * FROM career_knowledge_link WHERE id=?',(identifier,)).fetchone())}
        _save_idempotent(connection,key,'career_knowledge_link_archive',payload,result,now)
        return result


def read_links(connection,*,page=1,archived=False,source_key=None):
    where=' WHERE archived=?';args=[int(archived)]
    if source_key is not None:where+=' AND source_key=?';args.append(source_key)
    total=connection.execute('SELECT count(*) FROM career_knowledge_link'+where,args).fetchone()[0]
    pages=max(1,(total+19)//20);page=min(max(1,page),pages)
    return {'items':[dict(row) for row in connection.execute('SELECT * FROM career_knowledge_link'+where+' ORDER BY rowid DESC LIMIT 20 OFFSET ?',(*args,(page-1)*20))],
        'total':total,'page':page,'page_count':pages,'archived':archived}
