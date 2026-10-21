"""One-hop graphs, complete relation lists and note-citation backlinks are read-only."""
import json
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.plugins.wiki.relations import relation_view, topic_tree
from app.plugins.wiki.services.topics import create_topic, get_topic, link_question, save_revision
from app.storage.database import connect_database
from tests.test_wiki_evidence import new_version
from tests.test_wiki_pages import headers
from tests.test_wiki_topics import change, questions, related


def test_topic_tree_keeps_children_with_their_parent_and_stable_sibling_order():
    rows=[{'id':'a','parent_id':None,'sort_order':1,'title':'A'},
          {'id':'b','parent_id':None,'sort_order':0,'title':'B'},
          {'id':'c','parent_id':'a','sort_order':0,'title':'C'},
          {'id':'d','parent_id':'a','sort_order':-1,'title':'D'}]
    roots,flat=topic_tree(rows)
    assert [row['id'] for row in roots]==['b','a']
    assert [row['id'] for row in flat]==['b','a','d','c']
    assert [row['depth'] for row in flat]==[0,0,1,1]


def test_deep_saved_tree_is_available_without_python_recursion_limit():
    rows=[{'id':str(index),'parent_id':str(index-1) if index else None,'sort_order':index,'title':str(index)} for index in range(1500)]
    _,flat=topic_tree(rows)
    assert len(flat)==1500 and flat[-1]['depth']==1499


def test_graph_reuses_topic_summary_and_never_infers_relations_from_shared_questions(database):
    pool=questions(database)
    center=create_topic(database,'Current','current')
    shared=create_topic(database,'Shares a question','shared')
    link_question(database,center['id'],pool[0]['id'],center['version'],'main-link')
    link_question(database,shared['id'],pool[0]['id'],shared['version'],'shared-link')
    view=relation_view(database,center['id'])
    assert view['total_neighbors']==view['total_edges']==0
    assert view['nodes'][0]['summary']['total_unique']==1
    assert 'body_text' not in json.dumps(view)


def test_all_relation_kinds_and_directions_are_distinct_and_rendered_once(database):
    parent=create_topic(database,'Parent','parent')
    center=create_topic(database,'Current','current',parent_id=parent['id'])
    child=create_topic(database,'Child','child',parent_id=center['id'])
    before=create_topic(database,'Before','before')
    after=create_topic(database,'After','after')
    peer=create_topic(database,'Peer','peer')
    related(database,before,center,'pre',kind='prerequisite')
    related(database,center,after,'post',kind='prerequisite')
    related(database,center,peer,'peer-link')
    # A child may also have an independently declared relationship.
    related(database,center,child,'child-related')
    related(database,peer,center,'same-peer-reversed')
    view=relation_view(database,center['id'])
    assert view['total_neighbors']==5 and len(view['nodes'])==6 and view['total_edges']==6
    assert len(view['edges'])==6
    lanes={row['id']:row['lane'] for row in view['items']}
    assert lanes[parent['id']]=='parent' and lanes[before['id']]=='prerequisite'
    assert lanes[peer['id']]=='related' and lanes[child['id']]=='child' and lanes[after['id']]=='dependent'
    assert {row['label'] for row in view['edges']}=={'上级主题','子主题','相关主题','前置主题','后续主题'}


def test_more_than_thirty_nodes_are_paginated_without_losing_nodes_or_parallel_edges(database):
    center=create_topic(database,'Current','current')
    others=[create_topic(database,f'Neighbor {index:02}','n'+str(index),sort_order=index) for index in range(35)]
    for index,other in enumerate(others):
        related(database,center,other,'rel'+str(index))
    related(database,others[0],center,'also-prerequisite',kind='prerequisite')
    first=relation_view(database,center['id'])
    second=relation_view(database,center['id'],page=2)
    assert first['total_neighbors']==35 and first['total_edges']==36
    assert len(first['nodes'])==30 and first['remaining_neighbors']==6
    assert len(second['nodes'])==7 and second['remaining_neighbors']==29
    assert {row['id'] for row in first['items']}|{row['id'] for row in second['items']}=={row['id'] for row in others}
    assert len(first['edges'])+len(second['edges'])==36
    assert sum(len(row['relations']) for row in first['items'])==len(first['edges'])
    assert relation_view(database,center['id'],page=999)['page']==2


@pytest.mark.parametrize('lane',['prerequisite','child','related'])
def test_layout_has_no_overlapping_node_boxes_even_at_page_limit(database,lane):
    center=create_topic(database,'Center','center')
    for index in range(29):
        other=create_topic(database,'非常长的主题标题需要在图上折行并且在普通列表完整保留'+str(index),'n'+str(index),
                           parent_id=center['id'] if lane=='child' else None)
        if lane!='child':
            related(database,other,center,'r'+str(index),kind=lane)
    view=relation_view(database,center['id'])
    assert len(view['nodes'])==30
    for index,node in enumerate(view['nodes']):
        assert 0<=node['x']<=680 and node['y']>=0 and len(node['lines'])<=2
        for other in view['nodes'][index+1:]:
            assert node['x']+220<=other['x'] or other['x']+220<=node['x'] or node['y']+84<=other['y'] or other['y']+84<=node['y']


def test_backlinks_only_current_notes_citing_direct_questions_without_body_or_exposure(database):
    pool=questions(database)
    center=create_topic(database,'Current','current')
    child=create_topic(database,'Child','child',parent_id=center['id'])
    link_question(database,center['id'],pool[0]['id'],center['version'],'main-link')
    link_question(database,child['id'],pool[1]['id'],child['version'],'child-link')
    citing=create_topic(database,'Citing note','citing')
    other=create_topic(database,'Cites child only','other')
    for topic,question in [(citing,pool[0]),(other,pool[1])]:
        save_revision(database,topic['id'],'PRIVATE NOTE BODY',[{'kind':'question_version','target':question['current_version_id'],'label':'PRIVATE LABEL'}],
                       topic['version'],topic['current_revision_id'],'note-'+topic['id'])
    new_version(database,pool[0]['id'])
    database.commit();before=list(database.iterdump())
    view=relation_view(database,center['id'])
    assert view['backlinks']['total']==1 and view['backlinks']['items'][0]['id']==citing['id']
    assert view['backlinks']['items'][0]['older_version_count']==1
    assert 'PRIVATE' not in json.dumps(view) and list(database.iterdump())==before
    current=get_topic(database,citing['id'])
    save_revision(database,citing['id'],'New note',[],current['version'],current['current_revision_id'],'uncite')
    assert relation_view(database,center['id'])['backlinks']['total']==0


def test_archived_neighbor_counts_and_links_are_retained_with_explicit_status(database):
    pool=questions(database)
    center=create_topic(database,'Main','main')
    neighbor=create_topic(database,'Archived','neighbor')
    link_question(database,neighbor['id'],pool[0]['id'],neighbor['version'],'link')
    related(database,center,neighbor,'related')
    change(database,get_topic(database,neighbor['id']),'archive',archived=True)
    # SSR usually has active-topic summaries; archived nodes still need real counts.
    data=relation_view(database,center['id'],summaries={center['id']:{'total_unique':0,'reinforce':0}})
    assert data['items'][0]['archived']==1 and data['items'][0]['summary']['total_unique']==1


def test_graph_get_and_ssr_are_query_only_and_expose_identical_nodes(monkeypatch):
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources',list)
    with TestClient(app) as client,closing(connect_database(app.state.database_path)) as db:
        center=create_topic(db,'Main','main')
        neighbor=create_topic(db,'Other','other')
        related(db,center,neighbor,'relation')
        db.commit();before=list(db.iterdump())
        db.execute('PRAGMA query_only=ON');view=relation_view(db,center['id']);db.execute('PRAGMA query_only=OFF')
        api=client.get(f"/api/wiki/topics/{center['id']}/graph")
        assert api.status_code==200 and api.headers['cache-control']=='no-store'
        assert {row['id'] for row in api.json()['nodes']}=={row['id'] for row in view['nodes']}
        page=client.get('/wiki',params={'topic_id':center['id']})
        assert page.status_code==200 and 'wiki-relationship-list' in page.text
        assert 'data-graph-topic="'+neighbor['id']+'"' in page.text
        assert list(db.iterdump())==before


@pytest.mark.parametrize('size',[20,120])
def test_relation_count_queries_do_not_grow_per_graph_node(database,size):
    pool=questions(database)
    center=create_topic(database,'Center','center')
    for index in range(size):
        other=create_topic(database,f'Neighbor {index:03}','neighbor'+str(index))
        link_question(database,other['id'],pool[0]['id'],other['version'],'link'+str(index))
        related(database,other,center,'related'+str(index))
    database.commit();statements=[];database.set_trace_callback(statements.append)
    view=relation_view(database,center['id'])
    database.set_trace_callback(None)
    assert view['total_neighbors']==size and len(view['nodes'])<=30
    assert len([value for value in statements if value.startswith(('SELECT','WITH'))])==14


def test_relation_api_double_version_cycle_and_saved_receipt(monkeypatch):
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources',list)
    with TestClient(app) as client,closing(connect_database(app.state.database_path)) as db:
        first=create_topic(db,'A','a');second=create_topic(db,'B','b');db.commit()
        url=f"/api/wiki/topics/{first['id']}/relations"
        payload={'to_topic_id':second['id'],'kind':'prerequisite','expected_from_version':first['version'],'expected_to_version':second['version']}
        saved=client.post(url,headers=headers('rel'),json=payload);assert saved.status_code==200,saved.text
        before=list(db.iterdump())
        assert client.post(url,headers=headers('rel'),json=payload).json()==saved.json()
        assert client.post(url,headers=headers('stale'),json=payload).status_code==409
        reverse={'to_topic_id':first['id'],'kind':'prerequisite','expected_from_version':get_topic(db,second['id'])['version'],
                 'expected_to_version':get_topic(db,first['id'])['version']}
        assert client.post(f"/api/wiki/topics/{second['id']}/relations",headers=headers('cycle'),json=reverse).status_code==422
        assert list(db.iterdump())==before
        assert db.execute('SELECT count(*) FROM question_exposure').fetchone()[0]==0
