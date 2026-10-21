import json
import re
from datetime import timedelta

from fastapi.testclient import TestClient

from app.learning.learning_clock import local_today
from app.learning.task_allocation import ensure_daily_plan
from app.learning.theory_scope import ROOT_ANCHOR, module_id
from app.main import app
from app.plugins.today.current_practice import current_daily_batch, draw_daily_batch
from app.storage.database import connect_database
from tests.test_student_workflow import pool
from tests.test_theory_scope import publish_tree


def _page_choices(html):
    code = re.search(r'id="code-target"[^>]*value="(\d+)"', html)
    theory = re.search(r'id="theory-target"[^>]*value="(\d+)"', html)
    scope = re.search(r'id="saved-theory-scope"[^>]*>(.*?)</script>', html)
    assert code and theory and scope
    return int(code[1]), int(theory[1]), json.loads(scope[1])


def _confirmed_yesterday(db, monkeypatch, today):
    pool(db, 8, 'code')
    publish_tree(db, 'theory-one')
    catalog = publish_tree(db, 'theory-two')
    selected = [module_id('theory-one', ROOT_ANCHOR)]
    with monkeypatch.context() as day_patch:
        day_patch.setattr('app.plugins.today.current_practice.local_today', lambda: today - timedelta(days=1))
        day_patch.setattr('app.learning.lifecycle.local_today', lambda: today - timedelta(days=1))
        draw_daily_batch(db, today - timedelta(days=1), 4, 1, {}, 'confirmed-yesterday',
                         '', selected, catalog['version'])
    return selected, catalog


def test_unconfirmed_shared_plan_keeps_last_confirmed_daily_preferences(monkeypatch):
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources', list)
    today = local_today()
    with TestClient(app) as client:
        db = connect_database(app.state.database_path)
        selected, _ = _confirmed_yesterday(db, monkeypatch, today)
        db.commit()
        assert _page_choices(client.get('/').text) == (4, 1, selected)

        # Review creates a shared empty plan before the learner confirms today's batch.
        plan_id = ensure_daily_plan(db, today, 'review-entry')['plan_id']
        db.commit()
        assert current_daily_batch(db, plan_id) is None
        for route in ('/free-practice', '/review', '/interview'):
            assert client.get(route).status_code == 200
        before = db.execute("SELECT COUNT(*) FROM task WHERE origin='daily' AND plan_id=?", (plan_id,)).fetchone()[0]
        page = client.get('/')
        assert page.status_code == 200
        assert _page_choices(page.text) == (4, 1, selected)
        assert db.execute("SELECT COUNT(*) FROM task WHERE origin='daily' AND plan_id=?", (plan_id,)).fetchone()[0] == before

        # An omitted scope in the API must use the same confirmed preference as the page.
        batch = draw_daily_batch(db, today, 4, 1, {}, 'confirmed-today', '', None, None)
        assert batch['theory_scope']['selected_ids'] == selected
        assert _page_choices(client.get('/').text) == (4, 1, selected)
        db.close()


def test_today_confirmation_takes_priority_over_yesterday(monkeypatch):
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources', list)
    today = local_today()
    with TestClient(app) as client:
        db = connect_database(app.state.database_path)
        _, catalog = _confirmed_yesterday(db, monkeypatch, today)
        selected = [module_id('theory-two', ROOT_ANCHOR)]
        batch = draw_daily_batch(db, today, 2, 1, {}, 'confirmed-today', '', selected, catalog['version'])
        db.commit()
        assert current_daily_batch(db, batch['plan_id']) == batch
        assert _page_choices(client.get('/').text) == (2, 1, selected)
        db.close()


def test_legacy_auto_batch_does_not_supply_new_day_preferences(monkeypatch):
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources', list)
    today = local_today()
    with TestClient(app) as client:
        db = connect_database(app.state.database_path)
        selected, catalog = _confirmed_yesterday(db, monkeypatch, today)
        other = [module_id('theory-two', ROOT_ANCHOR)]
        legacy = draw_daily_batch(db, today, 0, 1, {}, f'daily-auto:{today.isoformat()}', '',
                                  other, catalog['version'])
        db.commit()
        assert current_daily_batch(db, legacy['plan_id']) is None
        assert _page_choices(client.get('/').text) == (4, 1, selected)
        confirmed = draw_daily_batch(db, today, 1, 1, {}, 'explicit-today', '', None, None)
        assert confirmed['theory_scope']['selected_ids'] == selected
        db.close()


def test_no_confirmed_history_uses_current_defaults_without_creating_tasks(monkeypatch):
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources', list)
    today = local_today()
    with TestClient(app) as client:
        db = connect_database(app.state.database_path)
        publish_tree(db, 'theory-one')
        publish_tree(db, 'theory-two')
        plan_id = ensure_daily_plan(db, today, 'review-entry')['plan_id']
        db.commit()
        expected = [module_id(name, ROOT_ANCHOR) for name in ('theory-one', 'theory-two')]
        assert _page_choices(client.get('/').text) == (2, 3, expected)
        assert current_daily_batch(db, plan_id) is None
        assert db.execute('SELECT COUNT(*) FROM task WHERE plan_id=?', (plan_id,)).fetchone()[0] == 0
        db.close()
