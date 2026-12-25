import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.storage.database import connect_database, initialize_database
from tests.helpers import bind_test_runtime
from tests.quality_fixtures import quality_result


@pytest.fixture(autouse=True)
def isolated_app_data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Lifespan must never open the user's learning database during a test."""
    monkeypatch.setenv("LEARNING_DATA_DIR", str(tmp_path / "app-data"))
    monkeypatch.setenv("AGNES_API_KEY", "")
    monkeypatch.setattr('app.plugins.sources.bootstrap.load_initial_sources', lambda: [
        ('source-code', 'demo-code-document', 'https://example.feishu.cn/wiki/demo-code', 'code'),
        ('source-theory', 'demo-theory-document', 'https://example.feishu.cn/wiki/demo-theory', 'theory'),
    ])
    # Mock only the external reviewer, while still exercising its job and validation path.
    def reviewer(messages, **kwargs):
        context = json.loads(messages[1]['content'])
        return SimpleNamespace(content=json.dumps(quality_result(context['items'])), model='fixture-reviewer')
    monkeypatch.setattr('app.plugins.assessment.question_quality.client_for_config', lambda _: SimpleNamespace(complete=reviewer))
    from app.adapters.agnes import AgnesResponseError
    from app.core import model_execution
    from app.learning.theory_design_guide import DESIGN_PURPOSES
    from app.plugins.assessment import theory_design_jobs
    from app.plugins.sources.source_refresh import _jobs, _lock

    real_client = model_execution.client_for_config

    def model_client(config):
        # A synthetic credential in a legacy test must never send a new design request.
        if config['module'] in DESIGN_PURPOSES:
            raise AgnesResponseError('fixture: no theory model response configured')
        return real_client(config)

    monkeypatch.setattr(model_execution, 'client_for_config', model_client)
    yield
    with theory_design_jobs._lock:
        designs = [future for key, future in theory_design_jobs._scheduled.items()
                   if Path(key[0]).is_relative_to(tmp_path)]
    for future in designs:
        future.result(timeout=12)
    with _lock:
        owned = [(key, future) for key, future in _jobs.items()
                 if Path(key[0]).is_relative_to(tmp_path)]
    for key, future in owned:
        future.result(timeout=5)
        with _lock:
            if _jobs.get(key) is future:
                _jobs.pop(key, None)


@pytest.fixture
def refresh_futures(monkeypatch):
    """Observe dispatched workers even after the scheduler releases their handles."""
    from app.plugins.sources.source_refresh import _pool
    submit = _pool.submit
    futures = []

    def capture(*args, **kwargs):
        future = submit(*args, **kwargs)
        futures.append(future)
        return future

    monkeypatch.setattr(_pool, 'submit', capture)
    return futures


@pytest.fixture
def database(tmp_path: Path) -> sqlite3.Connection:
    connection = connect_database(tmp_path / "test.db")
    initialize_database(connection)
    from app.core.plugin_runtime import release_runtime

    bind_test_runtime(connection)
    yield connection
    release_runtime(connection)
    connection.close()


@pytest.fixture
def plugin_host(request):
    """Give explicit standalone service tests the real registered host context."""
    from contextlib import closing

    from app.core.plugin_runtime import release_runtime

    def activate(connection):
        path = Path(connection.execute('PRAGMA database_list').fetchone()[2])
        registry = bind_test_runtime(connection)

        def cleanup():
            with closing(connect_database(path)) as saved:
                release_runtime(saved)

        request.addfinalizer(cleanup)
        return registry

    return activate
