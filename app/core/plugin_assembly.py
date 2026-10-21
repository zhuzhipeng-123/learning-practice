"""Register validated contributions once, after checking conflicts with the host."""

import re

from fastapi import APIRouter
from fastapi.staticfiles import StaticFiles
from jinja2 import ChoiceLoader, FileSystemLoader, PrefixLoader

from app.core.plugin_manifest import PluginError


def _route_keys(routes, prefix=''):
    for route in routes:
        # FastAPI keeps included routers lazy on current supported releases.
        original = getattr(route, 'original_router', None)
        if original is not None:
            context = getattr(route, 'include_context', None)
            yield from _route_keys(original.routes, prefix + getattr(context, 'prefix', ''))
            continue
        path = getattr(route, 'path', None)
        methods = getattr(route, 'methods', None)
        if path is not None and methods:
            canonical = re.sub(r'\{[^}:]+(?=[:}])', '{', prefix + path)
            yield from ((method, canonical) for method in methods)


def install_plugins(app, registry, templates):
    if getattr(app.state, 'plugins', None) is not None:
        raise PluginError('plugins are already installed for this application process')
    routes, exceptions = set(_route_keys(app.routes)), set(app.exception_handlers)
    mounts = {getattr(route, 'path', '') for route in app.routes if not getattr(route, 'methods', None)}
    for plugin_id in registry.load_order:
        spec = registry.effective[plugin_id]
        for router in spec.routers:
            if not isinstance(router, APIRouter):
                raise PluginError(f'{plugin_id} routers must be APIRouter instances')
            for key in _route_keys(router.routes):
                if key in routes:
                    raise PluginError(f'duplicate route method/path: {key}')
                routes.add(key)
        for exception in spec.exceptions:
            if exception in exceptions:
                raise PluginError(f'duplicate exception handler: {exception.__name__}')
            exceptions.add(exception)
        if spec.static:
            path = f'/static/plugins/{plugin_id}'
            if path in mounts:
                raise PluginError(f'duplicate static mount: {path}')
            mounts.add(path)
    loaders = {plugin_id: FileSystemLoader(str(spec.templates)) for plugin_id, spec in registry.effective.items()
               if spec.templates is not None}
    if loaders:
        templates.env.loader = ChoiceLoader([templates.env.loader, PrefixLoader(loaders)])
    for plugin_id in registry.load_order:
        spec = registry.effective[plugin_id]
        for router in spec.routers:
            app.include_router(router)
        if spec.static:
            app.mount(f'/static/plugins/{plugin_id}', StaticFiles(directory=spec.static), name=f'plugin_{plugin_id}_static')
            # A general /static mount must not swallow a more specific plugin mount.
            route = app.router.routes.pop()
            app.router.routes.insert(0, route)
        for exception, handler in spec.exceptions.items():
            app.add_exception_handler(exception, handler)
    app.state.plugins = registry
    app.state.plugin_navigation = registry.navigation


def start_plugins(registry, context):
    """Called explicitly by the host lifespan, never by a page or status read."""
    for plugin_id in registry.load_order:
        hook = registry.effective[plugin_id].startup
        if hook is not None:
            hook(context)
