"""Source names are local presentation, with stable scope and frozen requests."""
import json
from contextlib import closing
from datetime import date

import pytest
from fastapi.testclient import TestClient

from app.learning.source_display import source_display
from app.learning.theory_scope import theory_catalog
from app.main import app
from app.plugins.sources.display import save_source_display
from app.plugins.today.current_practice import draw_daily_batch
from app.storage.database import connect_database, initialize_database
from tests.test_theory_scope import publish_tree


def test_unnamed_documents_use_readable_labels_without_internal_ids(monkeypatch):
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources', list)
    with TestClient(app) as client, closing(connect_database(app.state.database_path)) as db:
        publish_tree(db, 'private-document-one')
        publish_tree(db, 'private-document-two')
        db.commit()
        page = client.get('/')
        assert '未命名八股文档 1' in page.text and '未命名八股文档 2' in page.text
        assert '设置名称' in page.text
        assert 'document-private-document-one' not in page.text


def test_alias_is_pure_text_and_does_not_change_scope_or_confirmed_batch(monkeypatch):
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources', list)
    with TestClient(app) as client, closing(connect_database(app.state.database_path)) as db:
        publish_tree(db, 'display-source')
        db.commit()
        before = theory_catalog(db)
        day = date(2026, 9, 20)
        monkeypatch.setattr('app.plugins.today.current_practice.local_today', lambda: day)
        monkeypatch.setattr('app.learning.lifecycle.local_today', lambda: day)
        draw_daily_batch(db, day, 0, 1, {}, 'frozen-before-name', '', None, before['version'])
        facts = {table: [tuple(row) for row in db.execute(f'SELECT * FROM {table} ORDER BY rowid')]
                 for table in ('source','source_binding','question','question_version','daily_plan','task','attempt','review_round')}
        headers = {'X-Requested-With':'learning-practice','Idempotency-Key':'first-name'}
        body = {'alias':'<img src=x onerror=alert(1)>','expected_revision':0}
        response = client.post('/api/sources/display-source/display',headers=headers,json=body)
        assert response.status_code == 200, response.text
        after = theory_catalog(db)
        assert after['version'] == before['version']
        assert [node['id'] for node in after['nodes']] == [node['id'] for node in before['nodes']]
        page = client.get('/')
        assert '&lt;img src=x onerror=alert(1)&gt;' in page.text
        assert '<img src=x onerror=alert(1)>' not in page.text
        first = response.json()
        second = client.post('/api/sources/display-source/display',headers={**headers,'Idempotency-Key':'second-name'},
                             json={'alias':'New name','expected_revision':first['revision']})
        assert second.status_code == 200
        assert client.post('/api/sources/display-source/display',headers=headers,json=body).json() == first
        assert client.get('/api/sources/display-source/display').json()['alias'] == 'New name'
        assert client.post('/api/sources/display-source/display',headers={**headers,'Idempotency-Key':'stale-name'},
                           json={'alias':'stale','expected_revision':0}).status_code == 409
        assert client.post('/api/sources/display-source/display',headers=headers,
                           json={**body,'alias':'changed-key'}).status_code == 409
        cleared = client.post('/api/sources/display-source/display',headers={**headers,'Idempotency-Key':'clear-name'},
                              json={'alias':'','expected_revision':second.json()['revision']})
        assert cleared.status_code == 200 and cleared.json()['unnamed']
        for table, rows in facts.items():
            assert [tuple(row) for row in db.execute(f'SELECT * FROM {table} ORDER BY rowid')] == rows, table


def test_names_get_is_read_only_and_never_reads_feishu(monkeypatch):
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources', list)
    with TestClient(app) as client, closing(connect_database(app.state.database_path)) as db:
        publish_tree(db, 'named')
        db.commit()
        before = list(db.iterdump())
        for _ in range(2):
            response = client.get('/api/sources/named/display')
            assert response.status_code == 200
        assert before == list(db.iterdump())
        assert client.get('/api/sources/missing/display').status_code == 404


def test_saving_a_name_does_not_retire_unrelated_old_learning_tasks(monkeypatch):
    from datetime import timedelta

    from app.learning.learning_clock import local_today
    from app.learning.task_allocation import add_tasks, ensure_daily_plan
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources', list)
    with TestClient(app) as client, closing(connect_database(app.state.database_path)) as db:
        publish_tree(db, 'old-learning')
        db.commit()
        question=db.execute('SELECT id FROM question LIMIT 1').fetchone()[0]
        plan=ensure_daily_plan(db,local_today()-timedelta(days=2),'old-plan')
        task=add_tasks(db,plan['plan_id'],[question],'daily','old-task')['created_task_ids'][0]
        response=client.post('/api/sources/old-learning/display',headers={'X-Requested-With':'learning-practice',
                              'Idempotency-Key':'pure-rename'},json={'alias':'New label','expected_revision':0})
        assert response.status_code==200
        assert db.execute('SELECT status FROM task WHERE id=?',(task,)).fetchone()[0]=='pending'


@pytest.mark.parametrize('body', [{'alias':'x'*101,'expected_revision':0},
                                {'alias':'x','expected_revision':False}])
def test_invalid_names_are_definitely_rejected(body):
    with TestClient(app) as client:
        result = client.post('/api/sources/missing/display',headers={'X-Requested-With':'learning-practice',
                             'Idempotency-Key':'invalid-name'},json=body)
        assert result.status_code == 422


def test_root_page_title_is_real_and_never_taken_from_first_question(database):
    publish_tree(database, 'page-title')
    row = database.execute('SELECT ss.id,ss.blocks_json FROM source_snapshot ss JOIN source_sync_state st '
                           "ON st.snapshot_id=ss.id WHERE st.source_id='page-title'").fetchone()
    blocks = json.loads(row['blocks_json'])
    assert source_display(database, 'page-title')['unnamed']
    page = {'block_id':'real-page','block_type':1,'children':[],
            'page':{'elements':[{'text_run':{'content':'Real saved page title'}}]}}
    database.execute('UPDATE source_snapshot SET blocks_json=? WHERE id=?',
                     (json.dumps([page,*blocks]),row['id']))
    assert source_display(database, 'page-title')['label']=='Real saved page title'
    page['block_type']=3
    database.execute('UPDATE source_snapshot SET blocks_json=? WHERE id=?',
                     (json.dumps([page,*blocks]),row['id']))
    assert source_display(database, 'page-title')['unnamed']


def test_active_wiki_title_and_alias_priority_survive_remote_name_change(database):
    publish_tree(database, 'wiki-title')
    database.execute("INSERT INTO source_tree_member(root_source_id,node_token,source_id,path,obj_type,title,status) "
                     "VALUES('wiki-title','node','wiki-title','八股 > Remote name','docx','Remote name','active')")
    assert source_display(database, 'wiki-title')['label']=='八股 > Remote name'
    first = save_source_display(database, 'wiki-title', 'Same local name', 0, 'wiki-alias')
    database.execute("UPDATE source_tree_member SET path='八股 > New remote name' WHERE node_token='node'")
    assert source_display(database, 'wiki-title')['label']=='Same local name'
    cleared = save_source_display(database, 'wiki-title', '', first['revision'], 'wiki-clear')
    assert cleared['label']=='八股 > New remote name'


def test_same_alias_keeps_distinct_source_and_scope_identities(database):
    publish_tree(database, 'first')
    publish_tree(database, 'second')
    save_source_display(database, 'first', 'Shared name', 0, 'name-first')
    save_source_display(database, 'second', 'Shared name', 0, 'name-second')
    roots = [node for node in theory_catalog(database)['nodes'] if node['parent_id'] is None]
    assert len({node['id'] for node in roots})==2
    assert [node['label'] for node in roots]==['Shared name','Shared name']


def test_v22_migration_and_missing_source_code_backup_restore(tmp_path, monkeypatch):
    from app.core.exports import export_learning_data, verify_export
    from app.core.ownership import ownership_snapshots
    from scripts.restore_backup import restore_backup
    root = tmp_path/'prior'
    root.mkdir()
    with closing(connect_database(root/'learning.db')) as db:
        with monkeypatch.context() as old:
            old.setattr('app.storage.migrations.CURRENT_VERSION',22)
            initialize_database(db)
        db.execute("INSERT INTO source(id,document_id,wiki_url,question_type) VALUES('old','private-token','https://example.feishu.cn/docx/private-token','theory')")
        db.commit()
        before = [tuple(row) for row in db.execute('SELECT * FROM source')]
        initialize_database(db)
        from app.storage.migrations import CURRENT_VERSION
        assert db.execute('SELECT MAX(version) FROM schema_version').fetchone()[0]==CURRENT_VERSION
        assert len(list(root.glob('pre-migration-v22-*.db')))==1
        assert [tuple(row) for row in db.execute('SELECT * FROM source')]==before
        assert 'source_display' in ownership_snapshots(db)['sources']['owns_tables']
        save_source_display(db,'old','Archived local name',0,'archive-name')
        db.execute("UPDATE plugin_registry SET desired_enabled=0 WHERE plugin_id='sources'")
        db.commit()
        monkeypatch.setattr('app.core.plugin_registry.importlib.import_module',
                            lambda *args: pytest.fail('backup must not import source code'))
        archive=export_learning_data(db,tmp_path/'complete.zip',root/'media')
        assert verify_export(archive,tmp_path/'verify')['question_count']==0
    target=tmp_path/'restored-new'
    restore_backup(archive,target)
    with closing(connect_database(target/'learning.db')) as db:
        assert source_display(db,'old')['label']=='Archived local name'
