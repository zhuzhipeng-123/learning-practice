"""Subprocess acceptance against a private, actually reduced source checkout."""
import builtins
import importlib
import json
import os
import shutil
import socket
import subprocess
import sys
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path


def main():
    source = Path(sys.argv[1]).resolve()
    removed = set(sys.argv[2:])
    assert not (source / '.env').exists() and not (source / 'data').exists()
    original_import, original_dynamic = builtins.__import__, importlib.import_module
    def check(name):
        assert not any(name == 'app.plugins.' + item or name.startswith('app.plugins.' + item + '.') for item in removed), name
        if 'sources' in removed:
            assert not name.startswith('app.plugins.dependent'), name
    def guarded(name, *args, **kwargs):
        check(name)
        return original_import(name, *args, **kwargs)
    def dynamic(name, *args, **kwargs):
        check(name)
        return original_dynamic(name, *args, **kwargs)
    builtins.__import__, importlib.import_module = guarded, dynamic
    original_connect = socket.socket.connect
    def local_connect(self, address):
        if isinstance(address, tuple) and address[0] not in {'localhost', '127.0.0.1', '::1'}:
            raise AssertionError('external network blocked')
        return original_connect(self, address)
    socket.socket.connect = local_connect
    import app
    assert Path(app.__file__).resolve().is_relative_to(source)
    from app.adapters.agnes import AgnesClient
    from app.adapters.lark_cli import LarkCliClient
    def forbidden(*args, **kwargs):
        raise AssertionError('external service attempted')
    AgnesClient.complete = forbidden
    LarkCliClient.run_read = forbidden
    from fastapi.testclient import TestClient

    from app.core.assets import register_asset_bytes
    from app.core.exports import export_learning_data, verify_export
    from app.core.ownership import register_plugin_ownership
    from app.core.plugin_manifest import PluginManifest
    from app.domain import Submission
    from app.learning.interview import add_turn, start_session
    from app.learning.learning_clock import local_today
    from app.learning.practice import start_attempt, submit_code
    from app.learning.task_allocation import add_tasks, ensure_daily_plan
    from app.storage.database import connect_database, initialize_database
    from scripts.restore_backup import restore_backup
    from scripts.seed_p0 import seed

    data = Path(os.environ['LEARNING_DATA_DIR'])
    routes = {'sources':'/sources','today':'/','free_practice':'/free-practice','review':'/review',
              'knowledge_interview':'/interview','reflection':'/reflections'}
    if '--restored' in removed:
        from app.main import app as server
        with TestClient(server) as client:
            assert client.get('/settings').status_code==200
            for plugin_id,path in routes.items():
                assert client.get(path).status_code==200,plugin_id
            with closing(connect_database(data/'learning.db')) as db:
                assert db.execute('SELECT COUNT(*) FROM attempt WHERE submitted_at IS NOT NULL').fetchone()[0]==1
                assert db.execute('SELECT body FROM retained_note').fetchone()[0]=='Synthetic private plugin record'
                assert db.execute("SELECT body_text FROM wiki_topic_revision WHERE id='matrix-wiki-revision'").fetchone()[0]=='Synthetic retained Wiki note'
        return
    data.mkdir()
    (data / 'media').mkdir()
    seed()
    with closing(connect_database(data / 'learning.db')) as db:
        question = db.execute("SELECT q.id FROM question q JOIN question_version v ON v.id=q.current_version_id "
                              "WHERE q.question_type='code' AND v.material_status IN ('verified','complete','text_complete')").fetchone()[0]
        now = datetime.now(UTC)
        plan = ensure_daily_plan(db, local_today(), 'matrix-plan')
        task = add_tasks(db, plan['plan_id'], [question], 'daily', 'matrix-task')['created_task_ids'][0]
        session = start_session(db, task, now)
        add_turn(db, session, 'user', 'Saved synthetic interview evidence', now)
        task = add_tasks(db, plan['plan_id'], [question], 'daily', 'matrix-new-task')['created_task_ids'][0]
        db.execute('CREATE TABLE retained_note(id TEXT PRIMARY KEY,body TEXT)')
        db.execute("INSERT INTO retained_note VALUES('old','Synthetic private plugin record')")
        db.execute("INSERT INTO wiki_topic VALUES('matrix-wiki',NULL,'Retained topic',0,0,1,NULL)")
        db.execute("INSERT INTO wiki_topic_revision VALUES('matrix-wiki-revision','matrix-wiki',"
                   "'Synthetic retained Wiki note','manual',?,1)", (now.isoformat(),))
        db.execute("UPDATE wiki_topic SET current_revision_id='matrix-wiki-revision' WHERE id='matrix-wiki'")
        db.execute("INSERT INTO wiki_topic_question VALUES('matrix-wiki',?,'manual','',1,?,?)",
                   (question,now.isoformat(),now.isoformat()))
        db.commit()
        register_plugin_ownership(db, PluginManifest('retained', '0.1.0', 'app.plugins.retained.plugin:build_plugin',
                                                     (), (), (), ('retained_note',), ('retained/assets',), (), (), source))
        asset = register_asset_bytes(db, 'retained', b'%PDF synthetic historical asset')
        before = {table: [tuple(row) for row in db.execute(f'SELECT * FROM {table} ORDER BY rowid')]
                  for table in ('question','question_version','source','interview_session','interview_turn','retained_note','plugin_asset',
                                'wiki_topic','wiki_topic_revision','wiki_topic_question','wiki_topic_relation','wiki_topic_citation','wiki_topic_event')}
    from app.main import app as server
    headers = {'X-Requested-With':'learning-practice','Idempotency-Key':'matrix-submit'}
    with TestClient(server) as client:
        assert client.get('/health').status_code == client.get('/settings').status_code == 200
        if not list((source/'app/plugins').glob('*/plugin.json')):
            assert not server.state.plugins.effective
        state = client.get('/api/modules').json()
        by_id = {item['id']:item for item in state['modules']}
        if (source/'app/plugins/dependent').exists():
            if 'sources' in removed:
                assert by_id['dependent']['status']=='dependency_blocked'
                assert 'sources.public' in by_id['dependent']['reason']
                assert client.get('/dependent').status_code==404
            else:
                assert client.get('/dependent').json()=={'reader':True}
        for plugin_id in removed:
            assert by_id[plugin_id]['code_present'] is False and by_id[plugin_id]['status']=='missing_code'
            assert plugin_id not in server.state.plugins.effective
            assert not (source / 'app/plugins' / plugin_id).exists()
        for plugin_id, path in routes.items():
            response = client.get(path)
            expected = 200 if plugin_id not in removed or plugin_id=='today' else 404
            assert response.status_code == expected, (plugin_id,response.text)
            if expected==404:
                assert '模块当前不可用' in response.text
        assert client.get('/practice/'+task).status_code == client.get('/interview/'+session).status_code == 200
        dialogue = client.post(f'/api/interviews/{session}/dialogue',headers=headers)
        assert dialogue.status_code==200 and 'Saved synthetic interview evidence' in dialogue.text
        if 'reflection' in removed:
            assert 'plugins/reflection/reflections.js' not in client.get('/').text
        if 'assessment' in removed:
            assert 'practice_generation' not in server.state.plugins.model_tasks or server.state.plugins.capabilities.get('assessment.public') is None
        with closing(connect_database(data / 'learning.db')) as db:
            for table, rows in before.items():
                assert [tuple(row) for row in db.execute(f'SELECT * FROM {table} ORDER BY rowid')] == rows, table
            start_attempt(db, task, 'daily', now)
            result = submit_code(db, Submission(task, 'resident-submit', now, 'daily',code_self_result='cannot_solve'))
            assert result['review_round_id']
            archive=export_learning_data(db, data.parent/'complete.zip', data/'media')
            assert verify_export(archive, data.parent/'verification')['question_count']==4
            retained = {table:[tuple(row) for row in db.execute(f'SELECT * FROM {table} ORDER BY rowid')]
                        for table in ('question','question_version','task','attempt','review_round','retained_note','plugin_asset','plugin_registry',
                                      'wiki_topic','wiki_topic_revision','wiki_topic_question','wiki_topic_relation','wiki_topic_citation','wiki_topic_event')}
    restored = data.parent/'restored'
    restore_backup(archive, restored)
    with closing(connect_database(restored/'learning.db')) as db:
        initialize_database(db)
        for table, rows in retained.items():
            assert [tuple(row) for row in db.execute(f'SELECT * FROM {table} ORDER BY rowid')] == rows, table
        relative = db.execute('SELECT relative_path FROM plugin_asset WHERE id=?', (asset,)).fetchone()[0]
        assert (restored/relative).read_bytes()==b'%PDF synthetic historical asset'
    # Put back the same implementation, then use explicit desired state and normal lifespans.
    origin = Path(__file__).resolve().parents[2]
    for plugin_id in tuple(removed):
        shutil.copytree(origin/'app/plugins'/plugin_id, source/'app/plugins'/plugin_id,
                        ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
    removed.clear()
    os.environ['LEARNING_DATA_DIR'] = str(restored)
    result = subprocess.run([sys.executable, '-W', 'error', str(Path(__file__).resolve()), str(source), '--restored'],
                            cwd=source,env=os.environ,capture_output=True,text=True,timeout=30,check=False)
    assert result.returncode==0,result.stdout+result.stderr
    print(json.dumps({'removed_then_restored':sys.argv[2:],'question_count':4,'saved_attempts':1,'retained_assets':1}))


if __name__ == '__main__':
    main()
