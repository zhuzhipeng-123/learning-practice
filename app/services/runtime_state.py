"""Do not serve mixed Python, template and JavaScript versions after an edit."""

import asyncio
import hashlib
import os
from pathlib import Path

from starlette.middleware.base import BaseHTTPMiddleware

from app.routes.error_pages import error_response


def source_signature(root):
    files = []
    pending = [(root, '')]
    while pending:
        directory, prefix = pending.pop()
        with os.scandir(directory) as entries:
            for entry in entries:
                name = prefix + entry.name
                if entry.is_dir(follow_symlinks=False):
                    pending.append((entry.path, name + '/'))
                elif entry.name.endswith(('.py', '.html', '.js', '.css', '.json')) and entry.is_file():
                    stat = entry.stat()
                    with open(entry.path, 'rb') as source:
                        digest = hashlib.file_digest(source, 'sha256').hexdigest()
                    files.append((name, stat.st_mtime_ns, stat.st_size, digest))
    return tuple(sorted(files))


class RuntimeVersionGuard(BaseHTTPMiddleware):
    def __init__(self, app, source_root):
        super().__init__(app)
        self.source_root = Path(source_root)
        self.signature = source_signature(self.source_root)
        self._scan_lock = asyncio.Lock()
        self._pending = None

    async def _changed(self):
        async with self._scan_lock:
            # Seal this group before any files are read. Later arrivals need a fresh scan.
            self._pending = None
            return await asyncio.to_thread(source_signature, self.source_root) != self.signature

    async def dispatch(self, request, call_next):
        if self._pending is None:
            self._pending = asyncio.create_task(self._changed())
        try:
            changed = await asyncio.shield(self._pending)
        except OSError:
            changed = True
        if changed:
            return error_response(request, 503,
                '程序文件已更新，需要重启本地服务后继续。此次操作尚未执行；已有学习记录保留，当前页面中的输入请先另存。',
                '服务需要重新启动', request_state='failed', restart_required=True)
        return await call_next(request)
