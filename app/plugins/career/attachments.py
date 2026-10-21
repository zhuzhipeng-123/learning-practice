"""Optional original PDF storage only: no parsing and no background import work."""
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path, PureWindowsPath
from threading import RLock

from app.config import career_config_path
from app.core.assets import MAX_ASSET_BYTES, asset_path, data_root, register_asset_bytes
from app.core.idempotency import _load_idempotent, _save_idempotent
from app.core.ownership import OwnershipError
from app.core.plugin_runtime import require_plugin, runtime_token
from app.plugins.career.errors import CareerConflict, CareerError
from app.plugins.career.profiles import _observed_profile
from app.storage.transactions import transaction

_default_admission_lock=RLock()


def original_name(value):
    raw=str(value)
    value=PureWindowsPath(raw).name
    if (not value or len(value)>200 or not value.lower().endswith('.pdf') or
            value!=raw or any(char in value for char in '\\/:<>"|?*') or any(ord(char)<32 for char in value)):
        raise CareerError('请选择文件名不超过200字符的PDF原件。')
    return value


def _bytes(content):
    if not isinstance(content,bytes) or not 0<len(content)<=MAX_ASSET_BYTES:
        raise CareerError('原件必须在20MiB以内。')
    if not content.startswith(b'%PDF-'):
        raise CareerError('文件没有PDF标记；这里仅存原件，不解析内容。')


def _result(connection):
    row=connection.execute('SELECT resume_asset_id,resume_original_name,revision FROM career_profile WHERE id=1').fetchone()
    return {'asset_id':row['resume_asset_id'],'original_name':row['resume_original_name'],'profile_revision':row['revision']}


def _store(connection,content,name,revision,key,payload,owner):
    _bytes(content)
    with transaction(connection):
        saved=_load_idempotent(connection,key,'career_attachment_'+payload['kind'],payload)
        if saved is not None:
            return saved
        require_plugin(connection,'career',expected_token=owner)
        profile=_observed_profile(connection,revision)
        if profile['resume_asset_id']:
            old=connection.execute('SELECT sha256 FROM plugin_asset WHERE id=?',(profile['resume_asset_id'],)).fetchone()
            if old['sha256']!=hashlib.sha256(content).hexdigest():
                raise CareerConflict('已有简历原件；它不会被替换。请继续维护经历卡片。')
        else:
            try:
                asset=register_asset_bytes(connection,'career',content)
            except (OwnershipError,OSError):
                raise CareerError('原件无法安全登记，请核对已有文件与备份；经历卡片仍可使用。') from None
            require_plugin(connection,'career',expected_token=owner)
            connection.execute('UPDATE career_profile SET resume_asset_id=?,resume_original_name=?,revision=revision+1 WHERE id=1',(asset,name))
        result=_result(connection)
        _save_idempotent(connection,key,'career_attachment_'+payload['kind'],payload,result,datetime.now(UTC).isoformat())
        return result


def store_upload(connection,content,name,expected_revision,request_key,expected_digest):
    owner=runtime_token(connection)
    name=original_name(name)
    actual=hashlib.sha256(content).hexdigest()
    if actual!=expected_digest:
        raise CareerError('文件与待恢复请求不一致，请选择原文件；旧请求保留。')
    payload={'kind':'upload','name':name,'sha256':actual,'expected_revision':expected_revision}
    saved=_load_idempotent(connection,request_key,'career_attachment_upload',payload)
    if saved is not None:
        return saved
    return _store(connection,content,name,expected_revision,request_key,payload,owner)


def store_default(connection,expected_revision,request_key):
    owner=runtime_token(connection)
    with _default_admission_lock:
        return _store_default(connection,expected_revision,request_key,owner)


def _store_default(connection,expected_revision,request_key,owner):
    payload={'kind':'default','expected_revision':expected_revision}
    saved=_load_idempotent(connection,request_key,'career_attachment_default',payload)
    if saved is not None:
        return saved
    require_plugin(connection,'career',expected_token=owner)
    profile=_observed_profile(connection,expected_revision)
    if profile['resume_asset_id']:
        raise CareerConflict('已有原件，无需再次读取默认文件；请维护经历卡片。')
    try:
        config=career_config_path()
        if config.stat().st_size>16000:
            raise ValueError('config size')
        values=json.loads(config.read_text(encoding='utf-8'))
        if not isinstance(values,dict) or values.get('schema_version')!=1 or not isinstance(values.get('default_resume_path'),str):
            raise ValueError('config shape')
        source=Path(values['default_resume_path']).expanduser()
        if not source.is_absolute() or str(source).startswith(('\\\\','//')):
            raise ValueError('local absolute PDF required')
        source=source.resolve(strict=True)
        if str(source).startswith(('\\\\','//')) or not source.is_file() or source.stat().st_size>MAX_ASSET_BYTES:
            raise ValueError('source shape')
        name=original_name(source.name)
        with source.open('rb') as handle:
            content=handle.read(MAX_ASSET_BYTES+1)
    except (OSError,ValueError,TypeError):
        raise CareerError('默认原件配置或文件不可用，请检查本机配置，或选择PDF存档；经历卡片仍可使用。') from None
    return _store(connection,content,name,expected_revision,request_key,payload,owner)


def attachment_receipt(connection,request_key):
    row=connection.execute("SELECT result_json FROM idempotency_record WHERE request_key=? AND operation IN ('career_attachment_upload','career_attachment_default')",(request_key,)).fetchone()
    if row is None:
        return None
    return json.loads(row['result_json'])


def registered_original(connection):
    profile=connection.execute('SELECT resume_asset_id,resume_original_name FROM career_profile WHERE id=1').fetchone()
    row=connection.execute("SELECT * FROM plugin_asset WHERE id=? AND plugin_id='career' AND kind='resume'",(profile['resume_asset_id'],)).fetchone()
    if row is None:
        raise CareerError('尚未存档原件。')
    try:
        path=asset_path(data_root(connection),row['relative_path'])
        if not path.is_file() or path.stat().st_size!=row['byte_size']:
            raise OSError('asset missing')
        with path.open('rb') as content:
            if hashlib.file_digest(content,'sha256').hexdigest()!=row['sha256']:
                raise OSError('asset mismatch')
    except (OwnershipError,OSError):
        raise CareerError('原件缺失或损坏，请核对备份；已有经历与确认版本保留。') from None
    return path,profile['resume_original_name']
