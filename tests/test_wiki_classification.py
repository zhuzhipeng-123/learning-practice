"""Explicit whole-pool preview/adopt with no identity or learning-fact migration."""
import json
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from app.core.idempotency import IdempotencyConflictError
from app.core.model_budget import ModelInputError
from app.domain import QuestionDraft
from app.learning.sync import publish_snapshot
from app.main import app
from app.plugins.wiki.services.classification import (
    RULES,
    adopt_classification,
    classification_page,
    match_path,
    preview_classification,
    topic_identity,
    validate_rules,
)
from app.plugins.wiki.services.topics import (
    create_topic,
    get_topic,
    link_question,
    save_revision,
    update_topic,
)
from app.storage.database import connect_database
from tests.helpers import add_source


def publish_paths(db, paths, *, source_id='classify-source', revision='1', kind='theory'):
    if not db.execute('SELECT 1 FROM source WHERE id=?',(source_id,)).fetchone():
        add_source(db,source_id)
        db.execute('UPDATE source SET question_type=? WHERE id=?',(kind,source_id))
    drafts = [QuestionDraft(source_id, 'document-'+source_id, kind, 'feishu',
                            f'anchor-{index}', (f'anchor-{index}',), (f'reference-{index}',),
                            path, f'Explain topic {index}', f'Reference {index}', 'complete')
              for index,path in enumerate(paths)]
    blocks = [{'block_id':f'anchor-{index}','children':[]} for index in range(len(paths))]
    publish_snapshot(db,source_id,revision,revision,blocks,drafts,'classify-test')
    db.commit()
    return [dict(row) for row in db.execute('SELECT q.id,q.current_version_id,b.source_id FROM question q '
                                           'JOIN source_binding b ON b.question_id=q.id WHERE b.source_id=? ORDER BY q.rowid',
                                           (source_id,))]


def adopt(db,preview,key='adopt'):
    return adopt_classification(db,preview['preview_key'],preview['fingerprint'],key)


def test_rules_match_whole_trimmed_segments_and_longest_prefix():
    assert match_path(' 八股 > Agent相关 > RAG > 向量检索 ') == 'rag'
    assert match_path('八股 > Agent > RAG') == 'rag'
    assert match_path('八股 > Agent相关 > MCP > Tools') == 'agent_mcp'
    assert match_path('八股 > Agent相关 > Other') == 'agent'
    assert match_path('八股 > Agentification > RAG') is None
    assert match_path('未知 > RAG') is None
    assert match_path('八股 >> Agent') is None
    with pytest.raises(ValueError,match='冲突'):
        validate_rules([('八股 > Agent','agent'),(' 八股>Agent ','rag')])
    with pytest.raises(ValueError):
        validate_rules([('八股 >> Agent','agent')])


def test_preview_only_freezes_local_pool_then_explicit_adopt_creates_seven_roots_and_material_child(database):
    pool = publish_paths(database,['八股 > Agent > RAG','八股 > Agent相关 > RAG','八股 > Agent相关 > MCP','未知 > SQL'])
    fact_tables = ('source','question','question_version','source_binding','task','attempt','evaluation','review_basis','valid_review_pass')
    facts = {table:[tuple(row) for row in database.execute(f'SELECT * FROM {table}')]
             for table in fact_tables}
    preview = preview_classification(database,'preview')
    assert database.execute('SELECT count(*) FROM wiki_topic').fetchone()[0] == 0
    assert database.execute('SELECT count(*) FROM wiki_topic_question').fetchone()[0] == 0
    page = classification_page(database,'preview')
    assert page['total'] == 4 and page['will_add'] == 3 and page['unclassified'] == 1
    assert 'Reference' not in json.dumps(page)
    result = adopt(database,preview)
    assert result['added_links'] == 3 and len(result['created_topic_ids']) == 8
    assert database.execute('SELECT count(*) FROM wiki_topic WHERE parent_id IS NULL').fetchone()[0] == 7
    assert database.execute('SELECT parent_id FROM wiki_topic WHERE id=?',(topic_identity('agent_mcp'),)).fetchone()[0] == topic_identity('agent')
    rag = database.execute('SELECT question_id FROM wiki_topic_question WHERE topic_id=?',(topic_identity('rag'),)).fetchall()
    assert {row[0] for row in rag} == {pool[0]['id'],pool[1]['id']}
    assert database.execute('SELECT count(*) FROM question_exposure').fetchone()[0] == 0
    for table, rows in facts.items():
        assert [tuple(row) for row in database.execute(f'SELECT * FROM {table}')] == rows,table


def test_manual_same_named_topic_keeps_its_own_identity_and_notes(database):
    pool = publish_paths(database,['八股 > Agent > RAG'])
    manual = create_topic(database,'RAG与检索','manual')
    manual = save_revision(database,manual['id'],'My local note',[],manual['version'],manual['current_revision_id'],'note')
    manual = link_question(database,manual['id'],pool[0]['id'],manual['version'],'manual-link')
    before = dict(manual)
    preview = preview_classification(database,'preview')
    adopt(database,preview)
    assert manual['id'] != topic_identity('rag')
    assert get_topic(database,manual['id']) == before
    assert database.execute('SELECT count(*) FROM wiki_topic_question WHERE question_id=? AND active=1',
                             (pool[0]['id'],)).fetchone()[0] == 2
    assert database.execute('SELECT body_text FROM wiki_topic_revision WHERE id=?',
                             (manual['current_revision_id'],)).fetchone()[0] == 'My local note'


def test_source_alignment_changes_do_not_reclassify_and_preview_explains_path_changes(database):
    pool = publish_paths(database,['八股 > Agent > RAG'])
    first = preview_classification(database,'first')
    adopt(database,first,'first-adoption')
    old_links = [tuple(row) for row in database.execute('SELECT * FROM wiki_topic_question')]
    publish_paths(database,['八股 > Agent相关 > MCP'],revision='2')
    assert [tuple(row) for row in database.execute('SELECT * FROM wiki_topic_question')] == old_links
    preview = preview_classification(database,'moved')
    page = classification_page(database,'moved')
    assert page['path_changed'] == 1 and page['will_add'] == 1
    adopt(database,preview,'explicit-append')
    assert database.execute('SELECT count(*) FROM wiki_topic_question WHERE question_id=? AND active=1',
                            (pool[0]['id'],)).fetchone()[0] == 2
    assert database.execute('SELECT source_path_at_link FROM wiki_topic_question WHERE topic_id=?',
                            (topic_identity('rag'),)).fetchone()[0] == '八股 > Agent > RAG'


@pytest.mark.parametrize('change', ['add','remove','availability','version','category','source','link','topic'])
def test_stale_whole_pool_preview_writes_nothing(database,change):
    pool = publish_paths(database,['八股 > Agent > RAG','八股 > ML'])
    topic = create_topic(database,'Manual','manual')
    topic = link_question(database,topic['id'],pool[0]['id'],topic['version'],'manual-link')
    preview = preview_classification(database,'preview')
    if change == 'add':
        publish_paths(database,['八股 > Agent'],source_id='new-source')
    elif change == 'remove':
        database.execute('UPDATE question SET current_version_id=NULL WHERE id=?',(pool[0]['id'],))
    elif change == 'availability':
        database.execute("UPDATE question SET source_status='missing_pending' WHERE id=?",(pool[0]['id'],))
    elif change == 'version':
        publish_paths(database,['八股 > Agent > RAG','八股 > ML'],revision='2')
        row = database.execute('SELECT * FROM question_version WHERE id=?',(pool[0]['current_version_id'],)).fetchone()
        values = list(row)
        values[0] = 'new-current-version'
        values[8] = 'changed-hash'
        database.execute('INSERT INTO question_version VALUES (' + ','.join('?' for _ in values) + ')',values)
        database.execute('UPDATE question SET current_version_id=? WHERE id=?',(values[0],pool[0]['id']))
    elif change == 'category':
        database.execute("UPDATE question_version SET category_path='八股 > Agent相关 > MCP' WHERE id=?",(pool[0]['current_version_id'],))
    elif change == 'source':
        add_source(database,'other-source')
        database.execute('UPDATE source_binding SET source_id=? WHERE question_id=?',('other-source',pool[0]['id']))
    elif change == 'link':
        database.execute('UPDATE wiki_topic_question SET active=0 WHERE topic_id=?',(topic['id'],))
    else:
        update_topic(database,topic['id'],'Changed',None,0,False,topic['version'],'rename')
    database.commit()
    before = list(database.iterdump())
    with pytest.raises(IdempotencyConflictError):
        adopt(database,preview)
    assert list(database.iterdump()) == before


def test_old_success_receipt_is_recovered_after_later_source_and_topic_changes(database):
    publish_paths(database,['八股 > Agent > RAG'])
    preview = preview_classification(database,'preview')
    first = adopt(database,preview)
    topic = get_topic(database,topic_identity('rag'))
    update_topic(database,topic['id'],'My renamed topic',topic['parent_id'],topic['sort_order'],False,topic['version'],'rename')
    publish_paths(database,['八股 > Agent相关 > MCP'],revision='2')
    before = list(database.iterdump())
    assert adopt(database,preview) == first
    assert preview_classification(database,'preview') == preview
    assert list(database.iterdump()) == before
    with pytest.raises(IdempotencyConflictError):
        adopt_classification(database,'preview','0'*64,'adopt')
    with pytest.raises(IdempotencyConflictError):
        adopt(database,preview,'new-key-on-old-preview')


def test_pending_candidates_code_and_derived_questions_are_excluded(database):
    pool = publish_paths(database,['八股 > Agent','八股 > ML'])
    database.execute("UPDATE question SET source_kind='derived' WHERE id=?",(pool[1]['id'],))
    publish_paths(database,['八股 > Agent'],source_id='code-source',kind='code')
    snapshot = database.execute("SELECT id FROM source_snapshot WHERE source_id='classify-source'").fetchone()[0]
    database.execute("INSERT INTO parser_candidate(id,source_id,snapshot_id,main_anchor_block_id,draft_json) "
                     "VALUES('candidate','classify-source',?,'candidate-anchor','{}')",(snapshot,))
    database.commit()
    candidates = [tuple(row) for row in database.execute('SELECT * FROM parser_candidate')]
    preview = preview_classification(database,'preview')
    assert [row['question_id'] for row in preview['snapshot']['pool']] == [pool[0]['id']]
    adopt(database,preview)
    assert [tuple(row) for row in database.execute('SELECT * FROM parser_candidate')] == candidates
    assert database.execute('SELECT count(*) FROM candidate_resolution').fetchone()[0] == 0


def test_preview_paginates_without_truncating_whole_adoption(database):
    publish_paths(database,['八股 > Agent > RAG']*65)
    preview = preview_classification(database,'preview')
    pages = [classification_page(database,'preview',number) for number in (1,2,3)]
    assert [len(page['items']) for page in pages] == [30,30,5]
    assert all(page['total'] == 65 for page in pages)
    ids = {item['question_id'] for page in pages for item in page['items']}
    assert len(ids) == 65
    assert adopt(database,preview)['added_links'] == 65
    assert database.execute('SELECT count(*) FROM wiki_topic_question').fetchone()[0] == 65


def test_budget_and_cap_reject_without_receipt_or_partial_topics(database,monkeypatch):
    publish_paths(database,['八股 > Agent > RAG']*12)
    before = list(database.iterdump())
    with monkeypatch.context() as budget:
        budget.setattr('app.core.model_budget.MODEL_INPUT_CHAR_LIMIT',100)
        with pytest.raises(ModelInputError):
            preview_classification(database,'too-large')
    assert list(database.iterdump()) == before
    with monkeypatch.context() as cap:
        cap.setattr('app.plugins.wiki.services.classification.MAX_QUESTIONS',11)
        with pytest.raises(ValueError,match='未截断'):
            preview_classification(database,'too-many')
    assert list(database.iterdump()) == before


def test_default_topic_edits_are_kept_and_archived_targets_fail_atomically(database):
    publish_paths(database,['八股 > Agent > RAG'])
    adopt(database,preview_classification(database,'first'),'first-adopt')
    rag = get_topic(database,topic_identity('rag'))
    renamed = update_topic(database,rag['id'],'Personal name',None,17,False,rag['version'],'rename')
    second = preview_classification(database,'second')
    assert classification_page(database,'second')['items'][0]['target_title'] == 'Personal name'
    assert adopt(database,second,'second-adopt')['added_links'] == 0
    assert get_topic(database,rag['id']) == renamed
    update_topic(database,rag['id'],'Personal name',None,17,True,renamed['version'],'archive')
    publish_paths(database,['八股 > Agent > RAG'],source_id='new-rag-source')
    archived = preview_classification(database,'archived')
    before = list(database.iterdump())
    with pytest.raises(IdempotencyConflictError,match='归档'):
        adopt(database,archived,'archived-adopt')
    assert list(database.iterdump()) == before


def test_rule_edits_invalidate_adoption_but_do_not_break_preview_receipt(database,monkeypatch):
    publish_paths(database,['八股 > Agent > RAG'])
    preview = preview_classification(database,'preview')
    monkeypatch.setattr('app.plugins.wiki.services.classification.RULES',[*RULES,('八股 > Agent > RAG > New','agent')])
    monkeypatch.setattr('app.plugins.wiki.services.classification.RULE_VERSION','wiki-paths-future')
    assert preview_classification(database,'preview') == preview
    with pytest.raises(IdempotencyConflictError):
        adopt(database,preview)


def test_unrelated_archived_root_is_kept_while_new_links_are_adopted(database):
    publish_paths(database,['八股 > Agent > RAG'])
    adopt(database,preview_classification(database,'first'),'first-adopt')
    data = get_topic(database,topic_identity('data'))
    update_topic(database,data['id'],data['title'],None,data['sort_order'],True,data['version'],'archive-empty-root')
    publish_paths(database,['八股 > ML'],source_id='new-ml')
    result = adopt(database,preview_classification(database,'new'),'new-adoption')
    assert result['added_links'] == 1
    assert get_topic(database,data['id'])['archived'] == 1


def test_grown_pool_beyond_cap_makes_old_preview_a_conflict(database,monkeypatch):
    publish_paths(database,['八股 > Agent'])
    preview = preview_classification(database,'preview')
    publish_paths(database,['八股 > ML'],source_id='new-ml')
    monkeypatch.setattr('app.plugins.wiki.services.classification.MAX_QUESTIONS',1)
    before = list(database.iterdump())
    with pytest.raises(IdempotencyConflictError):
        adopt(database,preview)
    assert list(database.iterdump()) == before


def test_http_preview_get_is_readonly_and_posts_do_not_retire_old_tasks(monkeypatch):
    from datetime import timedelta

    from app.learning.learning_clock import local_today
    from app.learning.task_allocation import add_tasks, ensure_daily_plan
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources',list)
    with TestClient(app) as client, closing(connect_database(app.state.database_path)) as db:
        pool = publish_paths(db,['八股 > Agent > RAG'])
        plan = ensure_daily_plan(db,local_today()-timedelta(days=2),'old-plan')
        task = add_tasks(db,plan['plan_id'],[pool[0]['id']],'daily','old-tasks')['created_task_ids'][0]
        headers = {'X-Requested-With':'learning-practice','Idempotency-Key':'preview'}
        preview = client.post('/api/wiki/classification/preview',headers=headers,json={})
        assert preview.status_code == 200,preview.text
        before = list(db.iterdump())
        for _ in range(2):
            read = client.get('/api/wiki/classification/preview',params={'request_key':'preview'})
            assert read.status_code == 200 and read.headers['cache-control']=='no-store'
            assert read.json() == preview.json()
        assert list(db.iterdump()) == before
        result = client.post('/api/wiki/classification/adopt',headers={**headers,'Idempotency-Key':'adopt'},
                              json={'preview_key':'preview','fingerprint':preview.json()['fingerprint']})
        assert result.status_code == 200 and result.json()['added_links']==1
        assert db.execute('SELECT status FROM task WHERE id=?',(task,)).fetchone()[0] == 'pending'
        assert client.get('/api/wiki/classification/preview',params={'request_key':'missing'}).status_code == 404
        assert client.post('/api/wiki/classification/preview',headers=headers,json={'unexpected':'criteria'}).status_code == 422


def test_preview_and_adoption_receipts_survive_backup_restore(database,tmp_path):
    from app.core.exports import export_learning_data
    from scripts.restore_backup import restore_backup
    publish_paths(database,['八股 > ML'])
    preview = preview_classification(database,'preview')
    result = adopt(database,preview)
    archive = export_learning_data(database,tmp_path/'full.zip',tmp_path/'media')
    restore_backup(archive,tmp_path/'new')
    with closing(connect_database(tmp_path/'new'/'learning.db')) as db:
        assert preview_classification(db,'preview') == preview
        assert adopt(db,preview) == result
        assert classification_page(db,'preview')['total'] == 1


def test_source_display_alias_does_not_change_semantic_classification(database):
    from app.plugins.sources.display import save_source_display
    publish_paths(database,['八股 > Agent > RAG'])
    preview = preview_classification(database,'preview')
    save_source_display(database,'classify-source','Personal document label',0,'alias')
    assert adopt(database,preview)['added_links'] == 1


def test_mid_adoption_database_failure_rolls_back_every_new_topic_and_link(database):
    import sqlite3
    pool = publish_paths(database,['八股 > Agent > RAG','八股 > Agent > RAG'])
    database.execute('CREATE TRIGGER synthetic_link_failure BEFORE INSERT ON wiki_topic_question '
                     "WHEN NEW.question_id='"+pool[1]['id']+"' BEGIN SELECT RAISE(ABORT,'synthetic write failure'); END")
    database.commit()
    preview = preview_classification(database,'preview')
    before = list(database.iterdump())
    with pytest.raises(sqlite3.IntegrityError,match='synthetic write failure'):
        adopt(database,preview)
    assert list(database.iterdump()) == before


def test_missing_sources_and_incomplete_material_remain_in_organization(database):
    pool = publish_paths(database,['八股 > ML']*3)
    database.execute("UPDATE question SET source_status='missing_pending' WHERE id=?",(pool[0]['id'],))
    database.execute("UPDATE question SET source_status='source_deleted' WHERE id=?",(pool[1]['id'],))
    database.execute('UPDATE source_binding SET active=0 WHERE question_id=?',(pool[1]['id'],))
    database.execute("UPDATE question_version SET material_status='media_required' WHERE id=?",(pool[2]['current_version_id'],))
    database.commit()
    preview = preview_classification(database,'preview')
    page = classification_page(database,'preview')
    assert page['total'] == 3
    assert {row['source_status'] for row in page['items']} == {'active','missing_pending','source_deleted'}
    assert 'media_required' in {row['material_status'] for row in page['items']}
    assert adopt(database,preview)['added_links'] == 3
    assert database.execute('SELECT count(*) FROM wiki_topic_question').fetchone()[0] == 3
    assert database.execute('SELECT source_status FROM question WHERE id=?',(pool[1]['id'],)).fetchone()[0] == 'source_deleted'


@pytest.mark.parametrize('broken', ['missing','ambiguous','migrated'])
def test_uncertain_source_identity_is_rejected_instead_of_silently_omitted(database,broken):
    pool = publish_paths(database,['八股 > Agent'])
    if broken == 'missing':
        database.execute('DELETE FROM source_binding WHERE question_id=?',(pool[0]['id'],))
    elif broken == 'migrated':
        database.execute("UPDATE source_binding SET active=0,confirmation_status='migrated' WHERE question_id=?",(pool[0]['id'],))
    else:
        add_source(database,'second-owner')
        row = list(database.execute('SELECT * FROM source_binding WHERE question_id=?',(pool[0]['id'],)).fetchone())
        row[0],row[2] = 'second-binding','second-owner'
        database.execute('INSERT INTO source_binding VALUES ('+','.join('?' for _ in row)+')',row)
    database.commit()
    before = list(database.iterdump())
    with pytest.raises(ValueError,match='来源身份'):
        preview_classification(database,'preview')
    assert list(database.iterdump()) == before


def test_active_binding_precedes_historical_non_migrated_source(database):
    pool = publish_paths(database,['八股 > Agent'])
    add_source(database,'current-owner')
    row = list(database.execute('SELECT * FROM source_binding WHERE question_id=?',(pool[0]['id'],)).fetchone())
    database.execute('UPDATE source_binding SET active=0 WHERE question_id=?',(pool[0]['id'],))
    row[0],row[2] = 'current-binding','current-owner'
    database.execute('INSERT INTO source_binding VALUES ('+','.join('?' for _ in row)+')',row)
    database.commit()
    preview = preview_classification(database,'preview')
    assert preview['snapshot']['pool'][0]['source_id'] == 'current-owner'
