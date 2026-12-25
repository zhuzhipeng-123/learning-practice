import sqlite3
from contextlib import asynccontextmanager, closing
from types import SimpleNamespace

from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from app.config import DOTENV_PATH, PROJECT_ROOT, learning_data_directory
from app.core.idempotency import IdempotencyConflictError
from app.core.job_recovery import recover_startup_jobs
from app.core.llm_config import normalize_model_settings
from app.core.model_budget import ModelInputError
from app.core.model_execution import run_module_job
from app.core.plugin_assembly import install_plugins, start_plugins
from app.core.plugin_runtime import (
    PluginUnavailable,
    application_registry,
    bind_runtime,
    release_runtime,
)
from app.learning.api import LearningAPI
from app.learning.interview import InterviewError
from app.learning.learning_clock import local_timestamp
from app.learning.practice import PracticeError
from app.learning.reflections import ReflectionError
from app.learning.review import ReviewError
from app.learning.theory_attempt_binding import TheoryBindingConflict
from app.routes.api import router as api_router
from app.routes.checkin import configure_checkin
from app.routes.error_pages import configure_error_pages, error_response
from app.routes.extended_api import router as extended_api_router
from app.routes.model_api import router as model_router
from app.routes.modules import router as module_router
from app.routes.pages import configure_pages
from app.security import LocalRequestGuard
from app.services.runtime_state import RuntimeVersionGuard
from app.storage.database import connect_database, initialize_database

PLUGIN_ROOT = PROJECT_ROOT / "app" / "plugins"

TEMPLATES = Jinja2Templates(directory=PROJECT_ROOT / "app" / "templates")


def asset_url(name):
    if name.startswith('plugins/'):
        _, plugin_id, relative = name.split('/', 2)
        path = PLUGIN_ROOT / plugin_id / 'static' / relative
    else:
        path = PROJECT_ROOT / 'app' / 'static' / name
    version = path.stat().st_mtime_ns
    return f'/static/{name}?v={version}'


TEMPLATES.env.globals['asset_url'] = asset_url
TEMPLATES.env.filters['local_timestamp'] = local_timestamp


@asynccontextmanager
async def lifespan(app: FastAPI):
    """A serving lifetime fixes its effective module set until normal shutdown."""
    load_dotenv(DOTENV_PATH, override=False)
    data_directory = learning_data_directory()
    data_directory.mkdir(parents=True, exist_ok=True)
    database_path = data_directory / 'learning.db'
    original_routes = list(app.router.routes)
    original_lifespan = app.router.lifespan_context
    original_loader = TEMPLATES.env.loader
    original_handlers = dict(app.exception_handlers)
    connection = connect_database(database_path)
    bound = False
    try:
        initialize_database(connection)
        normalize_model_settings(connection)
        app.state.database_path = database_path
        app.state.source_bootstrap_warning = None
        registry = application_registry(connection, PLUGIN_ROOT, {
            'learning.public': LearningAPI(), 'core.templates': TEMPLATES, 'core.model': run_module_job,
        })
        bind_runtime(connection, registry)
        bound = True
        install_plugins(app, registry, TEMPLATES)
        if 'today' not in registry.effective:
            from app.core.pages import configure_module_home
            app.include_router(configure_module_home(TEMPLATES))
        recover_startup_jobs(connection)
        start_plugins(registry, SimpleNamespace(connection=connection, app=app))
        connection.close()
        # The lifespan scope built middleware before plugin handlers were installed.
        # HTTP requests must compile the complete, fixed serving-lifetime mapping.
        app.middleware_stack = None
        yield
    finally:
        if bound:
            # A whole serving lifetime has ended; this is not a live module switch.
            with closing(connect_database(database_path)) as cleanup:
                release_runtime(cleanup)
        connection.close()
        app.router.routes[:] = original_routes
        app.router.lifespan_context = original_lifespan
        app.exception_handlers.clear()
        app.exception_handlers.update(original_handlers)
        app.middleware_stack = None
        app.state.plugins = None
        app.state.plugin_navigation = ()
        TEMPLATES.env.loader = original_loader
        TEMPLATES.env.cache.clear()
        app.openapi_schema = None


app = FastAPI(title="Learning Practice", lifespan=lifespan)


@app.exception_handler(sqlite3.OperationalError)
async def database_error(request, error):
    if "locked" in str(error).lower() or "busy" in str(error).lower():
        return error_response(request, 503, "题库正在保存，请稍后重试。已有回答和任务会保留。")
    return error_response(request, 500, "数据库操作失败，请查看服务日志。")


@app.exception_handler(Exception)
async def unexpected_error(request, error):
    return error_response(request, 500, "服务暂时出错，请重试；若仍失败，请反馈发生问题的操作。")


@app.exception_handler(ModelInputError)
async def model_input_error(request, error):
    return error_response(request, 422, str(error), request_state='failed')


async def domain_error(request, error):
    return error_response(request, 409, str(error))


for error_type in (PracticeError, ReviewError, IdempotencyConflictError, InterviewError, ReflectionError,
                   PluginUnavailable, TheoryBindingConflict):
    app.add_exception_handler(error_type, domain_error)
app.add_middleware(LocalRequestGuard)
app.add_middleware(RuntimeVersionGuard, source_root=PROJECT_ROOT / 'app')
configure_error_pages(app)
app.mount("/static", StaticFiles(directory=PROJECT_ROOT / "app" / "static"), name="static")
app.include_router(api_router)
app.include_router(model_router)
app.include_router(extended_api_router)
app.include_router(module_router)
app.include_router(configure_pages(TEMPLATES))
app.include_router(configure_checkin(TEMPLATES))


@app.get("/health")
def health() -> dict[str, str]:
    # Older launchers still check phase when reusing a running service.
    return {"status": "ok", "service": "learning-practice", "phase": "P0-P6 foundation"}
