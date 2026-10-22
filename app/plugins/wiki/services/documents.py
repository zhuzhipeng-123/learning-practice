"""Explicit note reads freeze the same revision and exposure set in one receipt."""
import hashlib
import json
from datetime import UTC, datetime

from app.core.idempotency import _load_idempotent, _save_idempotent
from app.learning.reference_corrections import _valid_https_source
from app.plugins.wiki.services.topics import (
    _observed,
    _request,
    exposure_question_ids,
    get_topic,
)
from app.storage.ids import new_id
from app.storage.transactions import atomic


def citations(connection, revision_id):
    result = []
    for row in connection.execute('SELECT * FROM wiki_topic_citation WHERE revision_id=? ORDER BY position',
                                   (revision_id,)):
        value = dict(row)
        target = row['question_version_id'] or row['source_id'] or row['url']
        value.update(target=target,href=None,newer_version=False)
        if row['kind']=='question_version':
            question = connection.execute('SELECT v.question_id,q.current_version_id FROM question_version v '
                                          'JOIN question q ON q.id=v.question_id WHERE v.id=?',(target,)).fetchone()
            if question:
                value.update(href=f"/questions/{question['question_id']}/history?version={target}",
                             newer_version=question['current_version_id']!=target)
        elif row['kind']=='source':
            source = connection.execute('SELECT wiki_url FROM source WHERE id=?',(target,)).fetchone()
            if source and _valid_https_source(source['wiki_url']):
                value['href'] = source['wiki_url']
        elif _valid_https_source(row['url']):
            value['href'] = row['url']
        result.append(value)
    return result


def topic_metadata(connection, topic_id):
    topic = get_topic(connection,topic_id)
    return {**topic,'citations':citations(connection,topic['current_revision_id'])}


@atomic
def reveal_note(connection, topic_id, expected_topic_version, expected_revision_id, request_key):
    payload = {'topic_id':topic_id,'expected_topic_version':expected_topic_version,
               'expected_revision_id':expected_revision_id}
    saved = _request(connection,request_key,'reveal',payload)
    if saved is not None:
        return saved
    topic = _observed(connection,topic_id,expected_topic_version)
    if topic['current_revision_id']!=expected_revision_id:
        from app.core.idempotency import IdempotencyConflictError
        raise IdempotencyConflictError('笔记修订已变化，请重新读取；草稿保留')
    revision = connection.execute('SELECT body_text FROM wiki_topic_revision WHERE id=? AND topic_id=?',
                                   (expected_revision_id,topic_id)).fetchone()
    ids = exposure_question_ids(connection,topic_id,expected_revision_id)
    from app.learning.exposure import expose_questions
    now = datetime.now(UTC).isoformat()
    expose_questions(connection,ids,now)
    fingerprint = hashlib.sha256(json.dumps(ids).encode()).hexdigest()
    connection.execute('INSERT INTO wiki_topic_event VALUES (?,?,?,?,?)',
        (new_id('wiki_event'),topic_id,'reveal',json.dumps({'revision_id':expected_revision_id,
         'topic_version':expected_topic_version,'exposed_question_count':len(ids),
         'exposed_question_hash':fingerprint}),now))
    result = {'topic_id':topic_id,'topic_version':expected_topic_version,'revision_id':expected_revision_id,
              'body_text':revision['body_text'],'citations':citations(connection,expected_revision_id),
              'exposed_at':now,'exposed_question_count':len(ids),'exposed_question_hash':fingerprint}
    _save_idempotent(connection,request_key,'wiki_reveal',payload,result,now)
    return result


@atomic
def start_question(connection, question_id, expected_version_id, review_choice, expected_round_id,
                   request_key, review_start, interview_start):
    from app.core.idempotency import IdempotencyConflictError
    from app.core.plugin_runtime import require_plugin
    from app.learning.learning_clock import local_today
    from app.learning.practice import add_question_to_review
    payload = {'question_id':question_id,'expected_version_id':expected_version_id,
               'review_choice':review_choice,'expected_round_id':expected_round_id}
    saved = _load_idempotent(connection,request_key,'wiki_start',payload)
    if saved is not None:
        return saved
    require_plugin(connection,'wiki')
    question = connection.execute('SELECT q.*,v.material_status,v.review_basis_id FROM question q '
        'JOIN question_version v ON v.id=q.current_version_id WHERE q.id=?',(question_id,)).fetchone()
    if not question or question['current_version_id']!=expected_version_id:
        raise IdempotencyConflictError('题目版本已变化，请重新读取题卡')
    pending = connection.execute("SELECT t.id FROM task t JOIN daily_plan p ON p.id=t.plan_id "
        "WHERE t.question_id=? AND t.status IN ('pending','in_progress') AND "
        "(t.origin NOT IN ('daily','free_practice') OR p.plan_date=?) ORDER BY t.rowid LIMIT 1",
        (question_id,local_today().isoformat())).fetchone()
    if pending:
        result = {'url':f"/practice/{pending['id']}"}
    else:
        active = connection.execute("SELECT * FROM review_round WHERE question_id=? AND status='active'",
                                    (question_id,)).fetchone()
        if active and active['review_basis_id']!=question['review_basis_id'] and review_choice is None:
            raise IdempotencyConflictError('复习库有旧依据，请明确选择保留或切换；未更改原轮次')
        if review_choice is not None and (not active or expected_round_id!=active['id']):
            raise IdempotencyConflictError('复习轮次已变化，请重新读取')
        continuing = active and (active['review_basis_id']==question['review_basis_id'] or review_choice=='keep_existing')
        if not continuing and (question['source_status']!='active' or question['material_status'] not in {'complete','verified','text_complete'}):
            raise ValueError('材料暂不可练，请先到学习记录核对来源与材料')
        if question['question_type']=='theory' or active:
            if review_start is None:
                raise ValueError('复习模块未启用，请到设置启用后开始；学习记录仍可查看')
            require_plugin(connection,'review')
            if question['question_type']=='theory':
                add_question_to_review(connection,question_id,'wiki_explicit',datetime.now(UTC),
                    expected_version_id,review_choice,expected_round_id,request_key+':enter')
            elif review_choice=='use_current':
                raise ValueError('代码题切换依据请在既有练习中明确自评；本次未更改原轮次')
            task = review_start(connection,question_id,local_today(),request_key+':start')
            result = {'url':f"/practice/{task['task_id']}"}
        else:
            if interview_start is None:
                raise ValueError('知识面试模块未启用，请到设置启用后开始')
            require_plugin(connection,'knowledge_interview')
            session = interview_start.start(connection,question_id,request_key+':interview')
            result = {'url':f"/interview/{session['session_id']}"}
    _save_idempotent(connection,request_key,'wiki_start',payload,result,datetime.now(UTC).isoformat())
    return result
