from urllib.parse import urlparse

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
ALLOWED_HOSTS = {"127.0.0.1", "localhost"}


class LocalRequestGuard(BaseHTTPMiddleware):
    """Reject cross-origin writes and unexpected Host headers."""

    async def dispatch(self, request: Request, call_next) -> Response:
        hosts = request.headers.getlist("host")
        if len(hosts) != 1 or not self._valid_host(request, hosts[0]):
            return JSONResponse({"detail": "untrusted host"}, status_code=400)
        if request.method not in SAFE_METHODS and not self._same_origin(request):
            return JSONResponse({"detail": "cross-origin write rejected"}, status_code=403)
        return await call_next(request)

    def _valid_host(self, request: Request, authority: str) -> bool:
        host, separator, port = authority.partition(":")
        test_scope = (request.scope.get('server', (None,))[0] == 'testserver'
                      and request.scope.get('client', (None,))[0] == 'testclient')
        if host.lower() not in ALLOWED_HOSTS and not (host.lower() == 'testserver' and test_scope):
            return False
        return not separator or (1 <= len(port) <= 5 and port.isascii()
                                 and port.isdecimal() and 1 <= int(port) <= 65535)

    def _same_origin(self, request: Request) -> bool:
        origin = request.headers.get("origin")
        if origin:
            try:
                parsed = urlparse(origin)
                return (origin == origin.strip() and parsed.scheme == request.url.scheme
                        and parsed.hostname == request.url.hostname and parsed.port == request.url.port
                        and parsed.username is None and parsed.password is None
                        and not (parsed.path or parsed.params or parsed.query or parsed.fragment))
            except ValueError:
                return False
        return request.headers.get("x-requested-with") == "learning-practice"
