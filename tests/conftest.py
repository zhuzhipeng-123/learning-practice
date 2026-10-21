import json
import sqlite3
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.storage.database import connect_database, initialize_database
from tests.quality_fixtures import quality_result


@pytest.fixture(autouse=True)
def isolated_app_data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Lifespan must never open the user's learning database during a test."""
    monkeypatch.setenv("LEARNING_DATA_DIR", str(tmp_path / "app-data"))
    monkeypatch.setenv("AGNES_API_KEY", "")
    monkeypatch.setenv('LEARNING_CAREER_CONFIG',str(tmp_path/'missing-career-config.json'))
    # Most service tests use synthetic September 2026 plans. Freeze the
    # submission guard so the suite stays deterministic after those dates;
    # rollover/expiry tests override this clock explicitly.
    monkeypatch.setattr("app.learning.practice.local_today", lambda: date(2026, 9, 1))
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources', lambda: [
        ('source-code', 'demo-code-document', 'https://example.feishu.cn/wiki/demo-code', 'code'),
        ('source-theory', 'demo-theory-document', 'https://example.feishu.cn/wiki/demo-theory', 'theory'),
    ])
    # Mock only the external reviewer, while still exercising its job and validation path.
    def reviewer(messages, **kwargs):
        context = json.loads(messages[1]['content'])
        return SimpleNamespace(content=json.dumps(quality_result(context['items'])), model='fixture-reviewer')
    monkeypatch.setattr('app.plugins.assessment.question_quality.client_for_config', lambda _: SimpleNamespace(complete=reviewer))
    from app.plugins.sources.source_refresh import _jobs, _lock
    yield
    with _lock:
        owned = [(key, future) for key, future in _jobs.items()
                 if Path(key[0]).is_relative_to(tmp_path)]
    for key, future in owned:
        future.result(timeout=5)
        with _lock:
            if _jobs.get(key) is future:
                _jobs.pop(key, None)


@pytest.fixture
def database(tmp_path: Path) -> sqlite3.Connection:
    connection = connect_database(tmp_path / "test.db")
    initialize_database(connection)
    from fastapi.templating import Jinja2Templates

    from app.core.model_execution import run_module_job
    from app.core.plugin_runtime import application_registry, bind_runtime, release_runtime
    from app.learning.api import LearningAPI
    root = Path(__file__).resolve().parents[1] / 'app'
    registry = application_registry(connection, root / 'plugins', {
        'core.templates': Jinja2Templates(directory=root / 'templates'),
        'core.model': run_module_job, 'learning.public': LearningAPI(),
    })
    bind_runtime(connection, registry)
    yield connection
    release_runtime(connection)
    connection.close()


@pytest.fixture
def plugin_host(request):
    """Give explicit standalone service tests the real registered host context."""
    from contextlib import closing

    from fastapi.templating import Jinja2Templates

    from app.core.model_execution import run_module_job
    from app.core.plugin_runtime import application_registry, bind_runtime, release_runtime
    from app.learning.api import LearningAPI
    root = Path(__file__).resolve().parents[1] / 'app'

    def activate(connection):
        path = Path(connection.execute('PRAGMA database_list').fetchone()[2])
        registry = application_registry(connection, root / 'plugins', {
            'core.templates': Jinja2Templates(directory=root / 'templates'),
            'core.model': run_module_job, 'learning.public': LearningAPI(),
        })
        bind_runtime(connection, registry)

        def cleanup():
            with closing(connect_database(path)) as saved:
                release_runtime(saved)

        request.addfinalizer(cleanup)
        return registry

    return activate
