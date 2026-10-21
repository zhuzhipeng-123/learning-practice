from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from app.learning.learning_clock import local_today


def page_context(request: Request, **values):
    registry = getattr(request.app.state, 'plugins', None)
    enabled = tuple(registry.effective) if registry else ()
    navigation = [] if 'today' in enabled else [('/', '模块入口')]
    navigation.extend((item.path, item.label) for item in (registry.navigation if registry else ()))
    navigation.append(('/settings', '设置与备份'))
    return {"request": request, 'page_day': local_today().isoformat(),
            'enabled_plugins': enabled, 'navigation': navigation,
            'source_bootstrap_warning': getattr(request.app.state, 'source_bootstrap_warning', None), **values}


def configure_module_home(templates):
    router = APIRouter()

    @router.get('/', response_class=HTMLResponse)
    def module_home(request: Request):
        return templates.TemplateResponse(request=request, name='module_home.html', context=page_context(request))

    return router
