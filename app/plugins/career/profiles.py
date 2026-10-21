"""One box per experience, with immutable explicitly confirmed interview versions."""
import hashlib
import json
from datetime import UTC, datetime

from app.core.idempotency import _load_idempotent, _save_idempotent
from app.core.plugin_runtime import require_plugin
from app.plugins.career.errors import CareerConflict, CareerError
from app.storage.ids import new_id
from app.storage.transactions import atomic

LABELS={'project':'项目经历','internship':'实习经历'}
EXPERIENCE_FIELDS=('kind','section_label','title','organization','role','period','content','sort_order')


def _text(value, limit, *, blank=False, strip=True):
    if not isinstance(value,str) or '\0' in value:
        raise CareerError('文字格式无效。')
    value=value.replace('\r\n','\n').replace('\r','\n')
    if len(value)>limit or (not blank and not value.strip()):
        raise CareerError(f'文字不能为空且最多{limit}字符。' if not blank else f'文字最多{limit}字符。')
    return value.strip() if strip else value


def digest(value):
    return hashlib.sha256(value.encode('utf-8')).hexdigest()


def _encoded(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'))


def _values(values):
    if not isinstance(values,dict) or set(values)!=set(EXPERIENCE_FIELDS) or values['kind'] not in {'project','internship','custom'}:
        raise CareerError('经历类型或字段无效。')
    result={key:_text(values[key],limit,blank=key in {'organization','role','period'},strip=key!='content')
            for key,limit in (('title',200),('organization',200),('role',200),('period',100),('content',20000))}
    result['kind']=values['kind']
    result['section_label']=LABELS.get(values['kind']) or _text(values['section_label'],40)
    if type(values['sort_order']) is not int or not -1_000_000<=values['sort_order']<=1_000_000:
        raise CareerError('经历顺序无效。')
    result['sort_order']=values['sort_order']
    return result


def _cards(connection):
    return [dict(row) for row in connection.execute('SELECT * FROM career_experience WHERE archived=0 ORDER BY sort_order,created_at,id')]


def _frozen_cards(cards):
    return [{key:row[key] for key in ('id','revision',*EXPERIENCE_FIELDS)} for row in cards]


def experience_hash(cards):
    return digest(_encoded(_frozen_cards(cards)))


def profile_metadata(connection, *, page=1,archive_page=1):
    profile=dict(connection.execute('SELECT * FROM career_profile WHERE id=1').fetchone())
    cards=_cards(connection)
    total=connection.execute('SELECT count(*) FROM resume_version').fetchone()[0]
    page_count=max(1,(total+19)//20)
    page=min(max(1,page),page_count)
    columns='id,parent_version_id,text_hash,experience_hash,confirmed_at,created_at,length(text) text_length,json_array_length(experiences_json) experience_count'
    versions=[dict(row) for row in connection.execute(f'SELECT {columns} FROM resume_version ORDER BY rowid DESC LIMIT 20 OFFSET ?',((page-1)*20,))]
    current=connection.execute(f'SELECT {columns} FROM resume_version WHERE id=?',(profile['current_resume_version_id'],)).fetchone()
    archive_total=connection.execute('SELECT count(*) FROM career_experience WHERE archived=1').fetchone()[0]
    archive_page_count=max(1,(archive_total+19)//20)
    archive_page=min(max(1,archive_page),archive_page_count)
    archived=[dict(row) for row in connection.execute(
        'SELECT id,kind,section_label,title,revision FROM career_experience WHERE archived=1 ORDER BY updated_at DESC,id LIMIT 20 OFFSET ?',
        ((archive_page-1)*20,))]
    fingerprint=experience_hash(cards)
    return {'profile':profile,'current':dict(current) if current else None,'experiences':cards,'versions':versions,
            'experience_hash':fingerprint,'has_unconfirmed_changes':not current or current['experience_hash']!=fingerprint,
            'total':total,'page':page,'page_count':page_count,'archived':archived,'archive_total':archive_total,
            'archive_page':archive_page,'archive_page_count':archive_page_count}


def read_confirmed_context(connection, version_id):
    row=connection.execute('SELECT * FROM resume_version WHERE id=?',(version_id,)).fetchone()
    if row is None:
        raise CareerError('确认版本不存在。')
    result=dict(row)
    try:
        cards=json.loads(result.pop('experiences_json'))
        if not isinstance(cards,list) or not 1<=len(cards)<=100 or digest(result['text'])!=result['text_hash']:
            raise ValueError('snapshot shape')
        identities=set()
        for card in cards:
            if set(card)!={'id','revision','content_span',*EXPERIENCE_FIELDS} or card['id'] in identities:
                raise ValueError('card shape')
            identities.add(card['id'])
            if not isinstance(card['id'],str) or not card['id'] or type(card['revision']) is not int or card['revision']<1:
                raise ValueError('card identity')
            if _values({key:card[key] for key in EXPERIENCE_FIELDS})!={key:card[key] for key in EXPERIENCE_FIELDS}:
                raise ValueError('card values')
            span=card['content_span']
            if (not isinstance(span,dict) or set(span)!={'start','end'} or
                    any(type(span[key]) is not int for key in span) or
                    not 0<=span['start']<=span['end']<=len(result['text']) or
                    result['text'][span['start']:span['end']]!=card['content']):
                raise ValueError('card span')
        if experience_hash(cards)!=result['experience_hash']:
            raise ValueError('snapshot fingerprint')
    except (ValueError,TypeError,KeyError):
        raise CareerError('确认版本的内容或范围不完整，请核对备份；当前经历卡片仍可使用。') from None
    result['experiences']=cards
    result['origin']='本人填写'
    return result


def _receipt(connection,key,operation,payload):
    _text(key,200)
    saved=_load_idempotent(connection,key,'career_'+operation,payload)
    if saved is None:
        require_plugin(connection,'career')
    return saved


def _finish(connection,key,operation,payload,result):
    _save_idempotent(connection,key,'career_'+operation,payload,result,datetime.now(UTC).isoformat())
    return result


def _advance_profile(connection):
    connection.execute('UPDATE career_profile SET revision=revision+1 WHERE id=1')
    return connection.execute('SELECT revision FROM career_profile WHERE id=1').fetchone()[0]


@atomic
def save_experience(connection, values, request_key, *, experience_id=None, expected_revision=None):
    values=_values(values)
    payload={'id':experience_id,'expected_revision':expected_revision,'values':values}
    saved=_receipt(connection,request_key,'experience_save',payload)
    if saved is not None:
        return saved
    now=datetime.now(UTC).isoformat()
    if experience_id is None:
        if len(_cards(connection))>=100:
            raise CareerError('最多保留100段活动经历，可先归档暂时不用的卡片。')
        experience_id=new_id('experience')
        connection.execute('INSERT INTO career_experience VALUES (?,?,?,?,?,?,?,?,?,1,0,?,?)',
                           (experience_id,*(values[key] for key in EXPERIENCE_FIELDS),now,now))
    else:
        row=connection.execute('SELECT revision,archived FROM career_experience WHERE id=?',(experience_id,)).fetchone()
        if row is None or row['archived'] or type(expected_revision) is not int or row['revision']!=expected_revision:
            raise CareerConflict('这段经历已更新或归档，请重读并比较；输入保留。')
        assignments=','.join(key+'=?' for key in EXPERIENCE_FIELDS)
        connection.execute(f'UPDATE career_experience SET {assignments},revision=revision+1,updated_at=? WHERE id=?',
                           (*(values[key] for key in EXPERIENCE_FIELDS),now,experience_id))
    revision=_advance_profile(connection)
    result={'experience':dict(connection.execute('SELECT * FROM career_experience WHERE id=?',(experience_id,)).fetchone()),
            'profile_revision':revision,'experience_hash':experience_hash(_cards(connection))}
    return _finish(connection,request_key,'experience_save',payload,result)


@atomic
def archive_experience(connection, experience_id, expected_revision, archived, request_key):
    payload={'id':experience_id,'expected_revision':expected_revision,'archived':archived}
    saved=_receipt(connection,request_key,'experience_archive',payload)
    if saved is not None:
        return saved
    row=connection.execute('SELECT * FROM career_experience WHERE id=?',(experience_id,)).fetchone()
    if row is None or type(expected_revision) is not int or row['revision']!=expected_revision or type(archived) is not bool:
        raise CareerConflict('这段经历已变化，请重读并比较。')
    if not archived and row['archived'] and len(_cards(connection))>=100:
        raise CareerError('活动经历已达100段，请先归档暂时不用的卡片。')
    if bool(row['archived'])!=archived:
        connection.execute('UPDATE career_experience SET archived=?,revision=revision+1,updated_at=? WHERE id=?',
                           (int(archived),datetime.now(UTC).isoformat(),experience_id))
        _advance_profile(connection)
    result={'experience_id':experience_id,'archived':archived,
            'profile_revision':connection.execute('SELECT revision FROM career_profile WHERE id=1').fetchone()[0]}
    return _finish(connection,request_key,'experience_archive',payload,result)


def _observed_profile(connection, revision):
    profile=connection.execute('SELECT * FROM career_profile WHERE id=1').fetchone()
    if type(revision) is not int or profile['revision']!=revision:
        raise CareerConflict('经历或当前版本已变化，请重读并比较后再确认；草稿保留。')
    return profile


@atomic
def confirm_experiences(connection, expected_revision, expected_experience_hash, request_key):
    payload={'expected_revision':expected_revision,'expected_experience_hash':expected_experience_hash}
    saved=_receipt(connection,request_key,'experience_confirm',payload)
    if saved is not None:
        return saved
    profile=_observed_profile(connection,expected_revision)
    cards=_cards(connection)
    fingerprint=experience_hash(cards)
    if fingerprint!=expected_experience_hash:
        raise CareerConflict('经历集合已变化，请重读后再确认。')
    if not cards:
        raise CareerError('先保存至少一段项目或实习经历。')
    text=''
    frozen=_frozen_cards(cards)
    for card in frozen:
        header=f"【{card['section_label']}】{card['title']}\n"
        metadata=' · '.join(card[key] for key in ('organization','role','period') if card[key])
        text+=header+(metadata+'\n' if metadata else '')
        start=len(text)
        text+=card['content']
        card['content_span']={'start':start,'end':len(text)}
        text+='\n\n'
    if len(text)>100000:
        raise CareerError('这一版总文字超过100000字符，请精简或归档暂时不用的经历后确认。')
    encoded=_encoded(frozen)
    if len(encoded)>600000:
        raise CareerError('这一版的结构化文字超过存储预算，请精简或归档暂时不用的经历后确认。')
    version_id=new_id('resume')
    now=datetime.now(UTC).isoformat()
    connection.execute('INSERT INTO resume_version VALUES (?,?,?,?,?,?,?,?,?)',
                       (version_id,profile['current_resume_version_id'],profile['resume_asset_id'],text,digest(text),
                        encoded,fingerprint,now,now))
    connection.execute('UPDATE career_profile SET current_resume_version_id=?,revision=revision+1 WHERE id=1',(version_id,))
    result={'version_id':version_id,'profile_revision':profile['revision']+1,'experience_hash':fingerprint,'confirmed_at':now}
    return _finish(connection,request_key,'experience_confirm',payload,result)


@atomic
def activate_resume(connection, version_id, expected_revision, request_key):
    payload={'version_id':version_id,'expected_revision':expected_revision}
    saved=_receipt(connection,request_key,'resume_activate',payload)
    if saved is not None:
        return saved
    profile=_observed_profile(connection,expected_revision)
    read_confirmed_context(connection,version_id)
    changed=profile['current_resume_version_id']!=version_id
    if changed:
        connection.execute('UPDATE career_profile SET current_resume_version_id=?,revision=revision+1 WHERE id=1',(version_id,))
    return _finish(connection,request_key,'resume_activate',payload,
                   {'version_id':version_id,'profile_revision':profile['revision']+int(changed)})
