"""Versioned local topic commands; original questions and outcomes stay resident."""
import hashlib
import json
import sqlite3
from datetime import UTC, datetime

from app.core.idempotency import IdempotencyConflictError, _load_idempotent, _save_idempotent
from app.core.plugin_runtime import require_plugin
from app.learning.exposure import expose_questions
from app.learning.reference_corrections import _valid_https_source
from app.storage.ids import new_id
from app.storage.transactions import atomic


def get_topic(connection, topic_id):
    row = connection.execute('SELECT t.*,length(r.body_text)>0 AS has_body FROM wiki_topic t '
                             'LEFT JOIN wiki_topic_revision r ON r.id=t.current_revision_id WHERE t.id=?',
                             (topic_id,)).fetchone()
    if row is None:
        raise ValueError('主题不存在')
    return dict(row)


def read_topics(connection, *, include_archived=False):
    return [dict(row) for row in connection.execute(
        'SELECT id,parent_id,title,sort_order,archived,version,current_revision_id FROM wiki_topic '
        'WHERE (? OR archived=0) ORDER BY sort_order,title,id', (include_archived,))]


def _text(value, maximum, *, blank=False):
    if not isinstance(value, str) or len(value) > maximum or (not blank and not value.strip()):
        raise ValueError('文字为空或超出长度限制')
    return value.strip()


def _version(value):
    if type(value) is not int or value < 1:
        raise ValueError('主题版本无效')


def _request(connection, request_key, action, payload):
    _text(request_key, 200)
    saved = _load_idempotent(connection, request_key, 'wiki_' + action, payload)
    if saved is None:
        require_plugin(connection, 'wiki')
    return saved


def _finish(connection, request_key, action, payload, topic_id, details, now):
    if len(json.dumps(details, ensure_ascii=False)) > 8000:
        raise ValueError('变更说明超出长度限制')
    connection.execute('INSERT INTO wiki_topic_event VALUES (?,?,?,?,?)',
                       (new_id('wiki_event'), topic_id, action, json.dumps(details), now))
    result = get_topic(connection, topic_id)
    _save_idempotent(connection, request_key, 'wiki_' + action, payload, result, now)
    return result


def _observed(connection, topic_id, version):
    _version(version)
    current = get_topic(connection, topic_id)
    if current['version'] != version:
        raise IdempotencyConflictError('主题已更新，请重读并比较；当前草稿保留')
    return current


def _parent(connection, topic_id, parent_id):
    if parent_id is None:
        return
    parent = get_topic(connection, parent_id)
    if parent['archived']:
        raise ValueError('不能放入已归档主题')
    if connection.execute('WITH RECURSIVE a(id) AS (SELECT ? UNION SELECT parent_id FROM wiki_topic t '
                          'JOIN a ON t.id=a.id WHERE parent_id IS NOT NULL) SELECT 1 FROM a WHERE id=?',
                          (parent_id, topic_id)).fetchone():
        raise ValueError('主题导航不能成环')


@atomic
def create_topic(connection, title, request_key, *, parent_id=None, sort_order=0):
    payload = {'title': title, 'parent_id': parent_id, 'sort_order': sort_order}
    saved = _request(connection, request_key, 'create', payload)
    if saved is not None:
        return saved
    title = _text(title, 200)
    if type(sort_order) is not int or abs(sort_order) > 1_000_000:
        raise ValueError('排序无效')
    topic_id, now = new_id('topic'), datetime.now(UTC).isoformat()
    _parent(connection, topic_id, parent_id)
    _insert_topic(connection, topic_id, title, parent_id, sort_order, now)
    return _finish(connection, request_key, 'create', payload, topic_id, {'parent_id': parent_id}, now)


def _insert_topic(connection, topic_id, title, parent_id, sort_order, now):
    """Insert one already-validated topic inside its caller's transaction."""
    revision_id = new_id('wiki_revision')
    connection.execute('INSERT INTO wiki_topic VALUES (?,?,?,?,0,1,NULL)', (topic_id, parent_id, title, sort_order))
    connection.execute("INSERT INTO wiki_topic_revision VALUES (?,?,?,'manual',?,1)", (revision_id, topic_id, '', now))
    connection.execute('UPDATE wiki_topic SET current_revision_id=? WHERE id=?', (revision_id, topic_id))


@atomic
def update_topic(connection, topic_id, title, parent_id, sort_order, archived, expected_version, request_key):
    payload = {'topic_id': topic_id, 'title': title, 'parent_id': parent_id, 'sort_order': sort_order,
               'archived': archived, 'expected_version': expected_version}
    saved = _request(connection, request_key, 'update', payload)
    if saved is not None:
        return saved
    current = _observed(connection, topic_id, expected_version)
    title = _text(title, 200)
    if type(archived) is not bool or type(sort_order) is not int or abs(sort_order) > 1_000_000:
        raise ValueError('归档或排序无效')
    _parent(connection, topic_id, parent_id)
    changed = (title, parent_id, sort_order, int(archived)) != tuple(current[key] for key in ('title','parent_id','sort_order','archived'))
    if changed:
        connection.execute('UPDATE wiki_topic SET title=?,parent_id=?,sort_order=?,archived=?,version=version+1 WHERE id=?',
                           (title, parent_id, sort_order, int(archived), topic_id))
    now = datetime.now(UTC).isoformat()
    return _finish(connection, request_key, 'update', payload, topic_id,
                   {'previous_parent_id': current['parent_id'], 'parent_id': parent_id, 'archived': archived}, now)


@atomic
def link_question(connection, topic_id, question_id, expected_version, request_key, *,
                  active=True, origin='manual', source_path_at_link=''):
    payload = {'topic_id': topic_id, 'question_id': question_id, 'expected_version': expected_version,
               'active': active, 'origin': origin, 'source_path_at_link': source_path_at_link}
    saved = _request(connection, request_key, 'link', payload)
    if saved is not None:
        return saved
    current = _observed(connection, topic_id, expected_version)
    if current['archived'] or type(active) is not bool:
        raise ValueError('归档主题不能修改关联，关联状态须有效')
    origin = _text(origin, 100)
    path = _text(source_path_at_link, 2000, blank=True)
    if not connection.execute('SELECT 1 FROM question WHERE id=?', (question_id,)).fetchone():
        raise ValueError('关联题目不存在')
    old = connection.execute('SELECT * FROM wiki_topic_question WHERE topic_id=? AND question_id=?',
                             (topic_id, question_id)).fetchone()
    now = datetime.now(UTC).isoformat()
    if old is None or (old['active'], old['origin'], old['source_path_at_link']) != (int(active), origin, path):
        connection.execute('INSERT INTO wiki_topic_question VALUES (?,?,?,?,?,?,?) ON CONFLICT(topic_id,question_id) '
                           'DO UPDATE SET active=excluded.active,origin=excluded.origin,'
                           'source_path_at_link=excluded.source_path_at_link,updated_at=excluded.updated_at',
                           (topic_id, question_id, origin, path, int(active), now, now))
        connection.execute('UPDATE wiki_topic SET version=version+1 WHERE id=?', (topic_id,))
    return _finish(connection, request_key, 'link', payload, topic_id, {'question_id': question_id, 'active': active}, now)


@atomic
def set_relation(connection, from_topic_id, to_topic_id, kind, expected_from_version, expected_to_version,
                 request_key, *, active=True):
    payload = {'from_topic_id': from_topic_id, 'to_topic_id': to_topic_id, 'kind': kind,
               'expected_from_version': expected_from_version, 'expected_to_version': expected_to_version, 'active': active}
    saved = _request(connection, request_key, 'relation', payload)
    if saved is not None:
        return saved
    first = _observed(connection, from_topic_id, expected_from_version)
    second = _observed(connection, to_topic_id, expected_to_version)
    if (from_topic_id == to_topic_id or kind not in {'related','prerequisite'} or type(active) is not bool
            or first['archived'] or second['archived']):
        raise ValueError('关系必须连接两个有效主题')
    source, target = sorted((from_topic_id, to_topic_id)) if kind == 'related' else (from_topic_id, to_topic_id)
    exists = connection.execute('SELECT 1 FROM wiki_topic_relation WHERE from_topic_id=? AND to_topic_id=? AND kind=?',
                                (source, target, kind)).fetchone()
    if bool(exists) != active:
        if active:
            try:
                connection.execute('INSERT INTO wiki_topic_relation VALUES (?,?,?)', (source, target, kind))
            except sqlite3.IntegrityError as error:
                raise ValueError('前置关系不能成环') from error
        else:
            connection.execute('DELETE FROM wiki_topic_relation WHERE from_topic_id=? AND to_topic_id=? AND kind=?',
                               (source, target, kind))
        connection.execute('UPDATE wiki_topic SET version=version+1 WHERE id IN (?,?)', (source, target))
    now = datetime.now(UTC).isoformat()
    result = _finish(connection, request_key, 'relation', payload, from_topic_id,
                    {'to_topic_id': to_topic_id, 'kind': kind, 'active': active}, now)
    return result


def _citations(connection, citations):
    if not isinstance(citations, list) or len(citations) > 100:
        raise ValueError('引用最多100条')
    rows = []
    for value in citations:
        if not isinstance(value, dict) or set(value) != {'kind','target','label'}:
            raise ValueError('引用字段无效')
        kind, target, label = value['kind'], _text(value['target'], 2000), _text(value['label'], 200)
        if not isinstance(kind, str) or kind not in ('url','question_version','source'):
            raise ValueError('引用类型无效')
        if kind == 'url':
            if not _valid_https_source(target):
                raise ValueError('引用须使用有效HTTPS地址')
        elif kind in {'question_version', 'source'}:
            table = 'question_version' if kind == 'question_version' else 'source'
            if not connection.execute(f'SELECT 1 FROM {table} WHERE id=?', (target,)).fetchone():
                raise ValueError('引用目标不存在')
        else:
            raise ValueError('引用类型无效')
        rows.append((kind, target if kind=='question_version' else None, target if kind=='source' else None,
                     target if kind=='url' else None, label))
    return rows


def exposure_question_ids(connection, topic_id, revision_id):
    return [row[0] for row in connection.execute(
        'SELECT question_id FROM wiki_topic_question WHERE topic_id=? AND active=1 UNION '
        'SELECT v.question_id FROM wiki_topic_citation c JOIN question_version v ON v.id=c.question_version_id '
        'WHERE c.revision_id=?', (topic_id, revision_id))]


@atomic
def save_revision(connection, topic_id, body_text, citations, expected_topic_version, expected_revision_id, request_key):
    payload = {'topic_id': topic_id, 'body_text': body_text, 'citations': citations,
               'expected_topic_version': expected_topic_version, 'expected_revision_id': expected_revision_id}
    saved = _request(connection, request_key, 'revision', payload)
    if saved is not None:
        return saved
    current = _observed(connection, topic_id, expected_topic_version)
    if current['current_revision_id'] != expected_revision_id:
        raise IdempotencyConflictError('正文修订已改变，请重新读取；当前草稿保留')
    if current['archived'] or not isinstance(body_text, str) or len(body_text) > 100000:
        raise ValueError('归档主题不能编辑，正文最多100000字符')
    rows = _citations(connection, citations)
    revision_id, now = new_id('wiki_revision'), datetime.now(UTC).isoformat()
    connection.execute("INSERT INTO wiki_topic_revision VALUES (?,?,?,'manual',?,0)", (revision_id, topic_id, body_text, now))
    connection.executemany('INSERT INTO wiki_topic_citation VALUES (?,?,?,?,?,?,?)',
                           [(revision_id, position, *row) for position, row in enumerate(rows)])
    connection.execute('UPDATE wiki_topic_revision SET sealed=1 WHERE id=?', (revision_id,))
    connection.execute('UPDATE wiki_topic SET current_revision_id=?,version=version+1 WHERE id=?', (revision_id, topic_id))
    ids = exposure_question_ids(connection, topic_id, revision_id)
    expose_questions(connection, ids, now)
    return _finish(connection, request_key, 'revision', payload, topic_id,
                   {'revision_id': revision_id, 'exposed_question_count': len(ids),
                    'exposed_question_hash': hashlib.sha256(json.dumps(ids).encode()).hexdigest()}, now)
