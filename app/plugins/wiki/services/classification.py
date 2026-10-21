"""Explicit local organization by complete source-path segments; no source writes."""
import hashlib
import json
from collections import Counter
from datetime import UTC, datetime
from uuid import NAMESPACE_URL, uuid5

from app.core import model_budget
from app.core.idempotency import IdempotencyConflictError, _load_idempotent, _save_idempotent
from app.core.model_budget import require_input_budget
from app.core.plugin_runtime import require_plugin
from app.plugins.wiki.services.topics import _insert_topic, _text
from app.storage.ids import new_id
from app.storage.transactions import atomic

RULE_VERSION = 'wiki-paths-v1'
MAX_QUESTIONS = 5000
PAGE_SIZE = 30
TAXONOMY = (
    ('agent', 'Agent与工具编排', None),
    ('rag', 'RAG与检索', None),
    ('llm', 'LLM架构与推理', None),
    ('post_training', '强化学习与后训练', None),
    ('data', '数据与SQL', None),
    ('ml', '机器学习/统计/因果', None),
    ('engineering', '算法与工程基础', None),
    ('agent_mcp', 'MCP', 'agent'),
)
RULES = (
    ('八股 > Agent > RAG', 'rag'),
    ('八股 > Agent相关 > RAG', 'rag'),
    ('八股 > Agent相关 > MCP', 'agent_mcp'),
    ('八股 > Agent', 'agent'),
    ('八股 > Agent相关', 'agent'),
    ('八股 > 大模型基础&进阶知识 > 大模型训练 > 大模型概念与架构', 'llm'),
    ('八股 > 大模型基础&进阶知识 > 大模型训练 > 模型训练&微调&测评', 'post_training'),
    ('八股 > 强化学习基础知识', 'post_training'),
    ('八股 > 强化学习基础知识-待定', 'post_training'),
    ('八股 > 神经网络基础&模型', 'ml'),
    ('八股 > ML', 'ml'),
    ('八股 > 计算机结构框架', 'engineering'),
    ('八股 > GPU&部署&推理优化', 'llm'),
)


def topic_identity(key):
    return 'topic_' + uuid5(NAMESPACE_URL, 'learning-practice/wiki-default/' + key).hex


def validate_rules(rules):
    targets = {row[0] for row in TAXONOMY}
    seen = {}
    for prefix, target in rules:
        if not isinstance(prefix, str) or target not in targets:
            raise ValueError('Wiki路径规则无效')
        segments = tuple(part.strip() for part in prefix.split('>'))
        if not all(segments) or len(prefix) > 2000:
            raise ValueError('Wiki路径规则包含空段或过长')
        if segments in seen and seen[segments] != target:
            raise ValueError('Wiki路径规则有同长度冲突')
        seen[segments] = target
    return tuple(sorted(seen.items(), key=lambda row: (-len(row[0]), row)))


def match_path(path, rules=None):
    segments = tuple(part.strip() for part in path.split('>'))
    if not all(segments):
        return None
    for prefix, target in rules if rules is not None else validate_rules(RULES):
        if segments[:len(prefix)] == prefix:
            return target
    return None


def _snapshot_rows(connection, sql, values=()):
    rows, size = [], 2
    for row in connection.execute(sql, values):
        value = dict(row)
        size += model_budget.input_size(value) + 2
        if size > model_budget.MODEL_INPUT_CHAR_LIMIT:
            raise model_budget.ModelInputError('本地整理超出单次请求预算，未截断题库；请检查资料范围')
        rows.append(value)
    return rows


def _snapshot(connection):
    rules = validate_rules(RULES)
    pool = _snapshot_rows(connection,
        'SELECT q.id question_id,v.id current_version_id,v.category_path,b.source_id,q.source_status,v.material_status '
        'FROM question q JOIN question_version v ON v.id=q.current_version_id '
        "LEFT JOIN source_binding b ON b.question_id=q.id AND b.confirmation_status!='migrated' "
        "AND (b.active=1 OR NOT EXISTS(SELECT 1 FROM source_binding a WHERE a.question_id=q.id "
        "AND a.active=1 AND a.confirmation_status!='migrated')) "
        "WHERE q.source_kind='feishu' AND q.question_type='theory' ORDER BY q.id,b.source_id LIMIT ?",
        (MAX_QUESTIONS + 1,))
    if len(pool) > MAX_QUESTIONS:
        raise ValueError('整理最多5000道题，未截断题库；请先检查本地题库范围')
    if (len({row['question_id'] for row in pool}) != len(pool)
            or any(row['source_id'] is None for row in pool)):
        raise ValueError('部分原题来源身份不明确，请先检查题库来源；未生成整理')
    topics = _snapshot_rows(connection,
        'SELECT id,parent_id,title,sort_order,archived,version,current_revision_id FROM wiki_topic ORDER BY id')
    links = _snapshot_rows(connection,
        'SELECT topic_id,question_id,origin,source_path_at_link,active FROM wiki_topic_question ORDER BY topic_id,question_id')
    return {'rule_version': RULE_VERSION, 'rules': [[list(prefix),target] for prefix,target in rules],
            'taxonomy': [{'key':key,'id':topic_identity(key),'title':title,
                          'parent_id':topic_identity(parent) if parent else None,'sort_order':order*10}
                         for order,(key,title,parent) in enumerate(TAXONOMY)],
            'pool': pool, 'topics': topics, 'links': links}


def _fingerprint(snapshot):
    return hashlib.sha256(json.dumps(snapshot, ensure_ascii=False, sort_keys=True,
                                     separators=(',', ':')).encode()).hexdigest()


@atomic
def preview_classification(connection, request_key):
    _text(request_key, 200)
    payload = {}
    saved = _load_idempotent(connection, request_key, 'wiki_classification_preview', payload)
    if saved is not None:
        return saved
    require_plugin(connection, 'wiki')
    snapshot = _snapshot(connection)
    now = datetime.now(UTC).isoformat()
    result = {'preview_key': request_key, 'fingerprint': _fingerprint(snapshot),
               'snapshot': snapshot, 'created_at': now, 'rule_version': RULE_VERSION}
    require_input_budget(result)
    _save_idempotent(connection, request_key, 'wiki_classification_preview', payload, result, now)
    return result


def _load_preview(connection, preview_key):
    _text(preview_key, 200)
    row = connection.execute('SELECT operation,result_json FROM idempotency_record WHERE request_key=?',
                             (preview_key,)).fetchone()
    if row is None or row['operation'] != 'wiki_classification_preview':
        raise ValueError('整理预览不存在，请先生成预览')
    return json.loads(row['result_json'])


def _proposals(preview):
    snapshot = preview['snapshot']
    rules = tuple((tuple(prefix),target) for prefix,target in snapshot['rules'])
    links = {(row['topic_id'],row['question_id']): row for row in snapshot['links']}
    paths = {}
    for row in snapshot['links']:
        if row['active'] and row['source_path_at_link']:
            paths.setdefault(row['question_id'],set()).add(row['source_path_at_link'])
    targets = {row['key']:row for row in snapshot['taxonomy']}
    topic_labels = {row['id']:row['title'] for row in snapshot['topics']}
    result = []
    for row in snapshot['pool']:
        target = match_path(row['category_path'],rules)
        topic_id = targets[target]['id'] if target else None
        existing = links.get((topic_id,row['question_id']))
        result.append({**row, 'target_key': target, 'target_topic_id': topic_id,
                       'target_title': topic_labels.get(topic_id,targets[target]['title'] if target else None),
                       'will_add': bool(target and not (existing and existing['active'])),
                       'path_changed': any(path != row['category_path'] for path in paths.get(row['question_id'],()))})
    return result


def classification_page(connection, preview_key, page=1):
    if type(page) is not int or page < 1:
        raise ValueError('页码无效')
    preview = _load_preview(connection,preview_key)
    proposals = _proposals(preview)
    total = len(proposals)
    page_count = max(1,(total+PAGE_SIZE-1)//PAGE_SIZE)
    page = min(page,page_count)
    items = proposals[(page-1)*PAGE_SIZE:page*PAGE_SIZE]
    versions = [row['current_version_id'] for row in items]
    prompts = {row['id']:row['prompt'] for row in connection.execute(
        'SELECT id,prompt FROM question_version WHERE id IN (' + ','.join('?' for _ in versions) + ')', versions)} if versions else {}
    return {'preview_key':preview_key,'fingerprint':preview['fingerprint'],'rule_version':preview['rule_version'],
            'created_at':preview['created_at'],'total':total,'page':page,'page_count':page_count,
            'will_add':sum(row['will_add'] for row in proposals),
            'unclassified':sum(row['target_key'] is None for row in proposals),
            'path_changed':sum(row['path_changed'] for row in proposals),
            'items':[{**row,'prompt':prompts.get(row['current_version_id'],'旧题版本不可读')} for row in items]}


@atomic
def adopt_classification(connection, preview_key, fingerprint, request_key):
    _text(request_key,200)
    payload = {'preview_key':preview_key,'fingerprint':fingerprint}
    saved = _load_idempotent(connection,request_key,'wiki_classification_adopt',payload)
    if saved is not None:
        return saved
    require_plugin(connection,'wiki')
    preview = _load_preview(connection,preview_key)
    try:
        current = _snapshot(connection)
    except ValueError as error:
        raise IdempotencyConflictError('可整理题库或规则已变化，请重新预览；未写入任何整理结果') from error
    if preview['fingerprint'] != fingerprint or _fingerprint(current) != fingerprint:
        raise IdempotencyConflictError('题库、主题或关联已变化，请重新预览；未写入任何整理结果')
    proposals = _proposals(preview)
    taxonomy = preview['snapshot']['taxonomy']
    wanted = {row['key'] for row in taxonomy if row['parent_id'] is None}
    wanted.update(row['target_key'] for row in proposals if row['target_key'])
    current_topics = {row['id']:row for row in preview['snapshot']['topics']}
    if any(current_topics.get(row['target_topic_id'],{}).get('archived') for row in proposals if row['will_add']):
        raise IdempotencyConflictError('整理目标包含已归档主题，请先恢复或手工整理；未更改原关联')
    if any(row['key'] in wanted and row['id'] not in current_topics
           and current_topics.get(row['parent_id'],{}).get('archived') for row in taxonomy):
        raise IdempotencyConflictError('新主题的父主题已归档，请先恢复或手工整理；未更改原关联')
    now = datetime.now(UTC).isoformat()
    created = []
    for row in taxonomy:
        topic_id = row['id']
        if row['key'] in wanted and topic_id not in current_topics:
            _insert_topic(connection,topic_id,row['title'],row['parent_id'],row['sort_order'],now)
            created.append(topic_id)
    changes = Counter()
    for row in proposals:
        if not row['will_add']:
            continue
        connection.execute('INSERT INTO wiki_topic_question VALUES (?,?,?,?,1,?,?) ON CONFLICT(topic_id,question_id) '
                           'DO UPDATE SET active=1,origin=excluded.origin,source_path_at_link=excluded.source_path_at_link,'
                           'updated_at=excluded.updated_at',
                           (row['target_topic_id'],row['question_id'],RULE_VERSION,row['category_path'],now,now))
        changes[row['target_topic_id']] += 1
    for topic_id in changes:
        connection.execute('UPDATE wiki_topic SET version=version+1 WHERE id=?',(topic_id,))
    for topic_id in sorted(set(created)|changes.keys()):
        details = {'preview_key':preview_key,'rule_version':RULE_VERSION,'added_links':changes[topic_id]}
        connection.execute('INSERT INTO wiki_topic_event VALUES (?,?,?,?,?)',
                           (new_id('wiki_event'),topic_id,'classification_adopt',json.dumps(details),now))
    result = {'preview_key':preview_key,'fingerprint':fingerprint,'total':len(proposals),
               'added_links':sum(changes.values()),'unclassified':sum(row['target_key'] is None for row in proposals),
               'created_topic_ids':created, 'retained_existing_links':sum(row['active'] for row in preview['snapshot']['links'])}
    _save_idempotent(connection,request_key,'wiki_classification_adopt',payload,result,now)
    return result
