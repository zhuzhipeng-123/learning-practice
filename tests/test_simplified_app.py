from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, date, datetime
from pathlib import Path
from threading import Barrier, BrokenBarrierError

from fastapi.testclient import TestClient

from app.core.assets import register_asset_bytes
from app.core.exports import export_learning_data
from app.domain import Submission
from app.learning.practice import add_question_to_review, start_attempt, submit_code
from app.main import app
from app.storage.database import connect_database
from scripts.restore_backup import restore_backup
from tests.test_practice_review import make_plan, seed_question


def test_same_review_request_overlapping_connections_returns_one_receipt(database, monkeypatch):
    import app.core.idempotency as receipts
    question = seed_question(database, 'code')
    path = Path(database.execute('PRAGMA database_list').fetchone()[2])
    barrier = Barrier(2)
    original = receipts._load_idempotent
    def synchronized(*args, **kwargs):
        result = original(*args, **kwargs)
        try:
            barrier.wait(timeout=.2)
        except BrokenBarrierError:
            pass
        return result
    monkeypatch.setattr(receipts, '_load_idempotent', synchronized)
    now = datetime.now(UTC)
    def execute(_):
        with closing(connect_database(path)) as connection:
            return add_question_to_review(connection, question, 'explicit_click', now,
                                          request_key='overlapping-review')
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(execute, range(2)))
    assert results[0] == results[1]
    assert database.execute('SELECT COUNT(*) FROM review_round').fetchone()[0] == 1


def test_retired_plugins_absent_and_retained_assets_and_records_restore(database, tmp_path):
    for name in ('wiki', 'career', 'career_interview', 'career_wiki'):
        assert not (Path(__file__).resolve().parents[1] / 'app/plugins' / name).exists()
    database.execute("INSERT INTO wiki_topic(id,title,sort_order,version) VALUES ('retained-topic','Historical topic',0,1)")
    database.execute("INSERT INTO career_experience VALUES ('retained-card','project','Project','Old project','','','','Private synthetic card',0,1,0,'2026-10-20','2026-10-20')")
    asset = register_asset_bytes(database, 'career', b'%PDF synthetic retained original')
    database.commit()
    before = {table: [tuple(row) for row in database.execute(f'SELECT * FROM {table}')]
              for table in ('wiki_topic', 'career_experience', 'plugin_asset', 'career_profile')}
    root = Path(database.execute('PRAGMA database_list').fetchone()[2]).parent
    archive = export_learning_data(database, tmp_path / 'retained.zip', root / 'media')
    restore_backup(archive, tmp_path / 'restored')
    with closing(connect_database(tmp_path / 'restored/learning.db')) as restored:
        for table, rows in before.items():
            assert [tuple(row) for row in restored.execute(f'SELECT * FROM {table}')] == rows
        relative = restored.execute('SELECT relative_path FROM plugin_asset WHERE id=?', (asset,)).fetchone()[0]
        assert (tmp_path / 'restored' / relative).read_bytes() == b'%PDF synthetic retained original'


def test_reduced_navigation_and_reflection_location(monkeypatch):
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources', list)
    with TestClient(app) as client:
        today = client.get('/').text
        for path in ('/wiki', '/career', '/career/materials', '/career/interviews', '/career/knowledge-links'):
            assert client.get(path).status_code == 404
            assert f'href="{path}"' not in today
        assert 'id="personal-reflection"' not in today
        assert 'id="personal-reflection"' in client.get('/reflections').text
        day = client.get('/days/2026-10-24').text
        assert 'href="/reflections">写今天的复盘' in day
        assert '/#daily-reflection' not in day
        sources = client.get('/sources').text
        assert sources.index('id="published-questions"') < sources.index('id="source-update"')
        assert '<details class="panel" id="source-update"><summary>' in sources


def test_admission_after_start_explains_non_counting(monkeypatch):
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources', list)
    monkeypatch.setattr('app.learning.lifecycle.local_today', lambda: date(2026, 9, 11))
    now = datetime(2026, 9, 11, 8, tzinfo=UTC)
    with TestClient(app) as client, closing(connect_database(app.state.database_path)) as database:
        question = seed_question(database, 'code')
        task = make_plan(database, 'code')
        start_attempt(database, task['id'], 'web', now)
        add_question_to_review(database, question, 'explicit_click', now)
        submit_code(database, Submission(task['id'], 'new-round-answer', now, 'web', code_self_result='can_solve'))
        html = client.get('/practice/' + task['id']).text
        assert '本次开始作答时尚未关联这轮复习' in html
        assert database.execute('SELECT COUNT(*) FROM valid_review_pass').fetchone()[0] == 0
