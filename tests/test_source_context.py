"""Frozen physical headings are shared across all question entry pages."""
import json
from datetime import UTC, datetime

import pytest

from app.learning.source_context import source_contexts
from app.learning.sync import publish_snapshot
from tests.helpers import add_source
from tests.test_docx_parser import heading, text_block
from tests.test_theory_scope import publish_tree
from tests.test_wiki_evidence import dialogue


def publish(db,kind='theory',*,prefix='八股 > Wiki路径',h1='原文一级',h2='原文二级',revision='1'):
    from app.parsers.docx import parse_docx_blocks
    if not db.execute("SELECT 1 FROM source WHERE id='heading-source'").fetchone():
        add_source(db,'heading-source')
        db.execute("UPDATE source SET question_type=?,wiki_url='https://example.feishu.cn/docx/Document' WHERE id='heading-source'",(kind,))
    blocks = ([heading('one',1,h1)] if h1 else [])+([heading('two',2,h2)] if h2 else [])
    blocks += [heading('question',3,'问题：怎么定位？' if kind=='theory' else 'Find the value'),text_block('reference','PRIVATE REFERENCE')]
    parsed = parse_docx_blocks('heading-source','document-heading-source',kind,blocks,prefix)
    publish_snapshot(db,'heading-source',revision,revision,blocks,[*parsed.published,*parsed.candidates],'heading-test')
    return dict(db.execute('SELECT q.id,q.current_version_id FROM question q JOIN source_binding b ON b.question_id=q.id WHERE b.source_id=?',('heading-source',)).fetchone())


@pytest.mark.parametrize('kind',['theory','code'])
def test_physical_h1_h2_do_not_use_wiki_prefix_or_question_title(database,kind):
    q=publish(database,kind)
    result=source_contexts(database,[q['current_version_id']])[q['current_version_id']]
    assert result['h1']=='原文一级' and result['h2']=='原文二级'
    assert result['url']=='https://example.feishu.cn/docx/Document#question'
    assert result['label']=='原题目录' and not result['derived']
    assert 'PRIVATE' not in json.dumps(result)


def test_frozen_version_does_not_borrow_new_source_tree(database):
    old=publish(database)
    latest=publish(database,h1='新一级',h2='新二级',revision='2')
    assert old['current_version_id']!=latest['current_version_id']
    values=source_contexts(database,[old['current_version_id'],latest['current_version_id']])
    assert values[old['current_version_id']]['h1']=='原文一级'
    assert values[latest['current_version_id']]['h1']=='新一级'


@pytest.mark.parametrize('h1,h2',[(None,'二级'),('一级',None),(None,None)])
def test_missing_level_stays_missing_without_category_guess(database,h1,h2):
    q=publish(database,h1=h1,h2=h2)
    value=source_contexts(database,[q['current_version_id']])[q['current_version_id']]
    assert value['h1']==h1 and value['h2']==h2
    assert value['available']


@pytest.mark.parametrize('url',['https://user:secret@example.feishu.cn/docx/Document','https://example.feishu.cn:0/docx/Document',
                                'https://example.feishu.cn/docx/Document\u2003','javascript:alert(1)'])
def test_unsafe_old_source_link_never_becomes_clickable(database,url):
    q=publish(database)
    database.execute('UPDATE source SET wiki_url=?',(url,))
    assert source_contexts(database,[q['current_version_id']])[q['current_version_id']]['url'] is None


def test_projection_is_query_only_and_batch_reads_snapshots_once(database):
    publish_tree(database,'many')
    versions=[row[0] for row in database.execute('SELECT current_version_id FROM question')]
    database.commit()
    before=list(database.iterdump())
    sql=[];database.set_trace_callback(sql.append);database.execute('PRAGMA query_only=ON')
    result=source_contexts(database,versions)
    database.execute('PRAGMA query_only=OFF');database.set_trace_callback(None)
    assert len(result)==len(versions)
    assert len([value for value in sql if value.startswith(('SELECT','WITH'))])==4
    assert list(database.iterdump())==before


def test_derived_interview_uses_session_frozen_parent_version(database):
    parent=publish(database)
    session=dialogue(database,parent['id'])
    publish(database,h1='Changed after interview',revision='2')
    now=datetime.now(UTC).isoformat()
    database.execute("INSERT INTO question(id,question_type,source_kind,current_version_id,created_at) VALUES ('child','theory','derived','child-v',?)",(now,))
    database.execute("INSERT INTO review_basis VALUES ('child-b','child','hash',?)",(now,))
    database.execute("INSERT INTO question_version VALUES ('child-v','child',NULL,'child-b','Child question','Reference','Generated','complete','hash',NULL,?)",(now,))
    database.execute('INSERT INTO interview_derivation VALUES (?,?,?,NULL,0)',('child',parent['id'],session))
    result=source_contexts(database,['child-v'])['child-v']
    assert result['h1']=='原文一级' and result['derived'] and result['label']=='源题目录'


def test_absent_or_ambiguous_snapshot_does_not_guess(database):
    q=publish(database)
    database.execute('UPDATE source_binding SET main_anchor_block_id=?',('no-longer-known',))
    result=source_contexts(database,[q['current_version_id'],'absent'])
    assert not result[q['current_version_id']]['available']
    assert result['absent']['h1'] is None


def test_historical_anchor_alias_retains_frozen_location(database):
    q=publish(database)
    database.execute("UPDATE source_binding SET main_anchor_block_id='new-question',anchor_aliases_json='[\"question\"]',confirmation_status='migrated',active=0")
    assert source_contexts(database,[q['current_version_id']])[q['current_version_id']]['h2']=='原文二级'


def test_custom_derived_without_frozen_parent_is_not_labelled_as_original(database):
    from tests.test_practice_review import seed_question
    seed_question(database,'theory')
    database.execute("UPDATE question SET source_kind='derived'")
    version=database.execute('SELECT current_version_id FROM question').fetchone()[0]
    result=source_contexts(database,[version])[version]
    assert result['label']=='原文目录不可确认' and result['url'] is None


@pytest.mark.parametrize('raw',['null','{}','["corrupt block"]','[{"block_id":"a","block_type":3,"heading1":{"elements":[null]}}]'])
def test_corrupt_frozen_blocks_show_missing_context_without_guess_or_crash(database,raw):
    q=publish(database)
    database.execute('UPDATE source_snapshot SET blocks_json=?',(raw,))
    result=source_contexts(database,[q['current_version_id']])[q['current_version_id']]
    assert not result['available'] and result['url'] is None


def test_table_cell_heading_does_not_replace_document_heading(database):
    q=publish(database)
    snapshot=database.execute('SELECT ss.id,ss.blocks_json FROM source_snapshot ss JOIN question_version v ON v.snapshot_id=ss.id WHERE v.id=?',(q['current_version_id'],)).fetchone()
    blocks=json.loads(snapshot['blocks_json'])
    blocks[2:2]=[{'block_id':'table','block_type':31,'children':['cell-heading']},heading('cell-heading',1,'NOT DOCUMENT H1')]
    database.execute('UPDATE source_snapshot SET blocks_json=? WHERE id=?',(json.dumps(blocks),snapshot['id']))
    result=source_contexts(database,[q['current_version_id']])[q['current_version_id']]
    assert result['h1']=='原文一级' and result['h2']=='原文二级'
