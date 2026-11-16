import json
import os
import re
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app

PROJECT_ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize(('path', 'title'), [
    ('/review', '复习库 · 学习练习'),
    ('/interview', '面试练习 · 学习练习'),
    ('/settings', '设置与备份 · 学习练习'),
])
def test_primary_page_titles_include_product_name(path, title):
    with TestClient(app) as client:
        response = client.get(path)
    assert response.status_code == 200
    assert f'<title>{title}</title>' in response.text


def test_install_verifier_runs_directly_outside_project_directory(tmp_path):
    completed = subprocess.run(
        [sys.executable, str(PROJECT_ROOT / 'scripts' / 'verify_install.py')],
        cwd=tmp_path, capture_output=True, text=True, check=False, timeout=30,
    )
    assert completed.returncode == 0, completed.stderr
    result = json.loads(completed.stdout)
    assert result['all_routes_ok'] is True
    assert result['routes']['/daily-checkin'] == 200
    assert result['all_resources_present'] is True
    assert result['resources']['static:plugins/sources/candidate.js'] is True


def test_install_verifier_discovers_new_template_assets(tmp_path):
    from scripts.verify_install import resource_status
    templates = tmp_path / 'app' / 'templates'
    templates.mkdir(parents=True)
    (templates / 'future.html').write_text("{{ asset_url('future.js') }}", encoding='utf-8')
    assert resource_status(tmp_path)['static:future.js'] is False
    static = tmp_path / 'app' / 'static'
    static.mkdir()
    (static / 'future.js').write_text('/* fixture */', encoding='utf-8')
    assert resource_status(tmp_path)['static:future.js'] is True


@pytest.mark.parametrize('arguments,code', [(['--help'],0),(['--output-dir','blocked-online'],2)])
def test_semantic_benchmark_cli_never_runs_without_explicit_online_flag(tmp_path,arguments,code):
    completed=subprocess.run([sys.executable,'-m','scripts.evaluation_benchmark',*arguments],cwd=tmp_path,
        env={**os.environ,'PYTHONPATH':str(PROJECT_ROOT),'AGNES_API_KEY':''},capture_output=True,text=True,timeout=30,check=False)
    assert completed.returncode==code,completed.stderr
    assert not (tmp_path/'blocked-online').exists()
    if code:assert '--run-online is required' in completed.stderr


def test_retained_semantic_benchmark_binds_runtime_and_keeps_fixture_out_of_tests(tmp_path,monkeypatch):
    from contextlib import closing
    from types import SimpleNamespace

    from app.core.plugin_runtime import runtime_for
    from app.storage.database import connect_database
    from scripts.evaluation_benchmark import run_benchmark
    cases=json.loads((PROJECT_ROOT/'scripts/fixtures/evaluation_cases.json').read_text(encoding='utf-8'))
    expected={case['answer']:case['expected'] for case in cases};calls=[]
    def complete(messages,**kwargs):
        context=json.loads(messages[1]['content']);calls.append(context)
        payload={'verdict':expected[context['user_answer']],'covered_points':[],'missing_points':[],
                 'errors':[],'brief_feedback':'Synthetic boundary response only.','evidence_refs':[]}
        return SimpleNamespace(content=json.dumps(payload),model='local-synthetic-benchmark')
    monkeypatch.setattr('app.plugins.assessment.evaluation_jobs.client_for_config',lambda _:SimpleNamespace(complete=complete))
    protected=tmp_path/'protected-data';protected.mkdir();(protected/'sentinel.txt').write_text('preserve',encoding='utf-8')
    monkeypatch.setenv('LEARNING_DATA_DIR',str(protected))
    directory=tmp_path/'benchmark';report=run_benchmark(directory)
    assert len(calls)==len(cases)==len(report['cases']) and all(row['passed'] for row in report['cases'])
    assert list(protected.iterdir())==[protected/'sentinel.txt']
    assert json.loads((directory/'results.json').read_text(encoding='utf-8'))==report
    with closing(connect_database(directory/'learning.db')) as db:
        assert runtime_for(db) is None
        assert db.execute('SELECT count(*) FROM attempt WHERE submitted_at IS NOT NULL').fetchone()[0]==len(cases)
        assert db.execute("SELECT count(*) FROM model_job WHERE owner_plugin_id='assessment' AND status='complete'").fetchone()[0]==len(cases)
        before=list(db.iterdump())
    with pytest.raises(ValueError,match='fresh benchmark directory'):run_benchmark(directory)
    with closing(connect_database(directory/'learning.db')) as db:assert list(db.iterdump())==before


@pytest.mark.parametrize('path,status', [('/missing-page', 404), ('/practice/missing', 404), ('/days/not-a-date', 422)])
def test_page_errors_offer_html_recovery(path, status):
    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get(path, headers={'Accept': 'text/html'})
    assert response.status_code == status
    assert response.headers['content-type'].startswith('text/html')
    assert '返回今天' in response.text
    assert '<html lang="zh-CN">' in response.text
    assert '<link rel="icon" href="/static/favicon.svg" type="image/svg+xml">' in response.text


@pytest.mark.parametrize('error', [RuntimeError('private stack details'), sqlite3.OperationalError('database is locked')])
def test_unexpected_page_error_preserves_navigation_without_leaking_internals(monkeypatch, error):
    def fail(*args, **kwargs):
        raise error
    monkeypatch.setattr('app.plugins.today.pages.heatmap', fail)
    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get('/')
    assert response.status_code == (503 if isinstance(error, sqlite3.OperationalError) else 500)
    assert response.headers['content-type'].startswith('text/html')
    assert '返回今天' in response.text
    assert str(error) not in response.text


def test_api_missing_resource_stays_json():
    with TestClient(app) as client:
        response = client.get('/api/missing-endpoint')
    assert response.status_code == 404
    assert response.headers['content-type'].startswith('application/json')


@pytest.mark.parametrize('change', ['edit', 'add', 'remove', 'same-stat'])
def test_runtime_changes_block_operations_before_mutation(tmp_path, change):
    from fastapi import FastAPI

    from app.services.runtime_state import RuntimeVersionGuard
    source = tmp_path / 'page.html'
    source.write_text('original', encoding='utf-8')
    service = FastAPI()
    calls = []
    @service.post('/api/save')
    def save():
        calls.append('saved')
        return {'saved': True}
    service.add_middleware(RuntimeVersionGuard, source_root=tmp_path)
    with TestClient(service) as client:
        assert client.post('/api/save').status_code == 200
        if change == 'edit':
            source.write_text('new template requiring new data', encoding='utf-8')
        elif change == 'add':
            (tmp_path / 'new.js').write_text('new API usage', encoding='utf-8')
        elif change == 'same-stat':
            before = source.stat()
            source.write_text('modified', encoding='utf-8')
            os.utime(source, ns=(before.st_atime_ns, before.st_mtime_ns))
            assert source.stat().st_size == before.st_size
            assert source.stat().st_mtime_ns == before.st_mtime_ns
        else:
            source.unlink()
        response = client.post('/api/save')
        assert response.status_code == 503
        assert response.json()['request_state'] == 'failed'
        assert response.json()['restart_required'] is True
        page = client.get('/')
        assert page.status_code == 503
        assert '服务需要重新启动' in page.text
        assert page.headers['content-type'].startswith('text/html')
    assert calls == ['saved']


@pytest.mark.parametrize('url', ['https://unrelated.test/?next=team.feishu.cn/wiki/Token',
    'https://team.feishu.cn/wiki/Token/extra', 'https://user:password@team.feishu.cn/docx/Token'])
def test_source_registration_rejects_misleading_links_before_external_read(database, url):
    from types import SimpleNamespace

    from app.plugins.sources.sources import SourceRegistrationError, inspect_and_register_source
    calls = []
    def inspect(args):
        calls.append(args)
        return SimpleNamespace(data={'type': 'docx', 'token': 'synthetic-document'})
    with pytest.raises(SourceRegistrationError):
        inspect_and_register_source(database, url, 'theory', client=SimpleNamespace(run_read=inspect))
    assert not calls


def test_registered_source_cannot_silently_keep_a_different_question_type(database):
    from app.plugins.sources.sources import SourceRegistrationError, register_source
    url = 'https://team.feishu.cn/docx/document?from=copy#reference'
    first = register_source(database, url, 'document', 'code')
    assert register_source(database, url, 'document', 'code') == first
    with pytest.raises(SourceRegistrationError, match='另一题型'):
        register_source(database, url, 'document', 'theory')


def test_today_displays_monthly_footprint_and_keeps_reflection_on_its_own_page():
    with TestClient(app) as client:
        html = client.get('/').text
    assert html.index('class="page-heading"') < html.index('heatmap-panel')
    assert html.index('id="plan-progress"') < html.index('id="daily-practice"')
    assert html.index('id="daily-practice"') < html.index('id="daily-plan"')
    assert html.index('id="daily-plan"') < html.index('heatmap-panel')
    assert 'id="daily-reflection"' not in html
    assert '<section class="panel heatmap-panel" aria-labelledby="learning-footprint">' in html
    assert 'class="heatmap-months"' in html and html.count('class="heatmap-month"') >= 6
    assert 'heatmap-scroll' not in html
    assert '?scope=daily" class="heatmap-cell' in html
    assert 'id="personal-reflection"' not in html
    with TestClient(app) as client:
        assert 'id="personal-reflection"' in client.get('/reflections').text


def test_practice_leaves_reference_maintenance_and_classic_actions_to_history(monkeypatch):
    from app.learning.learning_clock import local_today
    from app.plugins.knowledge_interview.interview_setup import prepare_pool_interview
    from app.plugins.today.current_practice import draw_daily_batch
    from app.storage.database import connect_database
    from tests.learning_fixtures import pool

    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources', list)
    with TestClient(app) as client:
        database = connect_database(app.state.database_path)
        pool(database, 2, 'theory')
        database.commit()
        batch = draw_daily_batch(database, local_today(), 0, 1, {}, 'b7-page', '')
        task_id = batch['task_ids'][0]
        task = database.execute('SELECT question_id,question_version_id FROM task WHERE id=?', (task_id,)).fetchone()
        database.execute('UPDATE question_version SET prompt=? WHERE id=?', ('很长的题目标题' * 80, task['question_version_id']))
        database.execute('UPDATE version_resources SET materials_json=? WHERE version_id=?', (json.dumps([
            {'block_id': 'prompt-image-a', 'kind': 'media', 'role': 'prompt', 'status': 'complete'},
            {'block_id': 'prompt-image-b', 'kind': 'media', 'role': 'prompt', 'status': 'complete'},
        ]), task['question_version_id']))
        database.commit()
        html = client.get(f'/practice/{task_id}').text
        assert '这道题的全部记录' not in html
        assert '标为经典面试题' not in html
        assert 'toggle-classic' not in html
        assert '修正本次冻结版本的参考' not in html
        assert '题目与参考维护' not in html and '#knowledge-editor' not in html
        assert f'/questions/{task["question_id"]}/history#attempt-history' not in html
        assert '查看练习记录' not in html
        assert f'data-question-version="{task["question_version_id"]}"' in html
        prompt_materials = client.get(
            f'/api/questions/{task["question_id"]}/versions/{task["question_version_id"]}/prompt-materials',
        ).json()['materials']
        assert [item['block_id'] for item in prompt_materials] == ['prompt-image-a', 'prompt-image-b']
        history = client.get(f'/questions/{task["question_id"]}/history').text
        assert 'id="knowledge-editor"' in history
        assert f'<option value="{task["question_version_id"]}"' in history
        assert '查看参考并编辑' in history
        assert 'data-classic-question=' in history
        assert '标为经典面试题' in history
        classic = client.post(
            f'/api/questions/{task["question_id"]}/classic',
            json={'is_classic': True},
            headers={'X-Requested-With': 'learning-practice'},
        )
        assert classic.status_code == 200 and classic.json() == {'is_classic': True}
        history = client.get(f'/questions/{task["question_id"]}/history').text
        assert '取消经典标记' in history
        interview = prepare_pool_interview(database, 'classic', '', 'classic-from-history')
        chosen = database.execute('SELECT t.question_id FROM interview_session s JOIN task t ON t.id=s.task_id WHERE s.id=?',
                                  (interview['session_id'],)).fetchone()[0]
        assert chosen == task['question_id']
        assert interview['message'] == ''
        database.close()


def test_classic_request_replay_keeps_newer_tab_choice(monkeypatch):
    from app.storage.database import connect_database
    from tests.learning_fixtures import pool

    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources', list)
    with TestClient(app) as client:
        database = connect_database(app.state.database_path)
        pool(database, 1, 'theory')
        database.commit()
        question_id = database.execute('SELECT id FROM question LIMIT 1').fetchone()[0]
        path = f'/api/questions/{question_id}/classic'
        headers = {'X-Requested-With': 'learning-practice'}

        def save(key, chosen, expected):
            return client.post(path, json={'is_classic': chosen, 'expected_is_classic': expected},
                               headers={**headers, 'Idempotency-Key': key})

        assert save('classic-first', True, False).json() == {'is_classic': True}
        assert save('classic-second', False, True).json() == {'is_classic': False}
        assert save('classic-first', True, False).json() == {'is_classic': True}
        assert client.get(path).json() == {'is_classic': False}
        assert save('classic-first', False, False).status_code == 409
        assert save('classic-stale', True, True).status_code == 409
        assert client.get(path).json() == {'is_classic': False}
        database.close()


def test_narrow_layout_and_rich_content_have_local_overflow_guards():
    css = Path('app/static/app.css').read_text(encoding='utf-8')
    # Guard declarations and selector relationships independently of line wrapping.
    css = re.sub(r'\s*([{};])\s*', r'\1', css)
    model_text = Path('app/static/model_text.js').read_text(encoding='utf-8')
    knowledge_editor = Path('app/static/knowledge_editor.js').read_text(encoding='utf-8')
    assert '@media(max-width:390px)' in css
    assert '.prose table{display:block;max-width:100%;overflow-x:auto' in css
    assert '.prompt-media{display:grid' in css
    assert 'button:focus-visible' in css and 'summary:focus-visible' in css
    assert "wrapper.style.overflowX = 'auto'" in model_text
    assert "new URLSearchParams(location.search).get('version')" in knowledge_editor


def test_today_plan_refresh_does_not_replace_reflection_region():
    script = Path('app/plugins/today/static/today.js').read_text(encoding='utf-8')
    assert "['daily-practice','plan-progress','practice-queue']" in script
    assert "window.addEventListener('pageshow'" in script
    assert "document.addEventListener('visibilitychange'" in script
    assert "'daily-reflection'" not in script
