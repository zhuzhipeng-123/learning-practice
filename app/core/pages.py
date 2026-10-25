from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from app.learning.learning_clock import local_today


def page_context(request: Request, **values):
    registry = getattr(request.app.state, 'plugins', None)
    enabled = tuple(registry.effective) if registry else ()
    page_day = local_today().isoformat()
    navigation = [] if 'today' in enabled else [('/', '模块入口')]
    secondary_navigation = []
    for item in registry.navigation if registry else ():
        target = secondary_navigation if item.section == 'secondary' else navigation
        target.append((item.path, item.label))
    secondary_navigation.extend([(f'/days/{page_day}', '今日记录'), ('/settings', '设置与备份')])
    return {"request": request, 'page_day': page_day,
            'enabled_plugins': enabled, 'navigation': navigation,
            'secondary_navigation': secondary_navigation,
            'source_bootstrap_warning': getattr(request.app.state, 'source_bootstrap_warning', None), **values}


def configure_module_home(templates):
    router = APIRouter()

    @router.get('/', response_class=HTMLResponse)
    def module_home(request: Request):
        return templates.TemplateResponse(request=request, name='module_home.html', context=page_context(request))

    return router
