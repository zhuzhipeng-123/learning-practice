import asyncio
from threading import Event

from app.services import runtime_state


def test_concurrent_checks_only_share_a_scan_that_has_not_started(tmp_path, monkeypatch):
    page = tmp_path / 'page.js'
    page.write_text('before')
    guard = runtime_state.RuntimeVersionGuard(None, tmp_path)
    scan = runtime_state.source_signature
    started, release = Event(), Event()
    scans = []

    def paused_scan(root):
        result = scan(root)
        scans.append(result)
        if len(scans) == 1:
            started.set()
            assert release.wait(5)
        return result

    async def serve(request):
        return 200

    async def run():
        first = asyncio.create_task(guard.dispatch(None, serve))
        try:
            assert await asyncio.to_thread(started.wait, 3)
            page.write_text('after')
            later = [asyncio.create_task(guard.dispatch(None, serve)) for _ in range(8)]
            await asyncio.sleep(0)
            later[0].cancel()
        finally:
            release.set()
        assert await first == 200
        assert await asyncio.gather(*later[1:]) == [503] * 7
        assert len(scans) == 2
        assert await guard.dispatch(None, serve) == 503
        assert len(scans) == 3

    monkeypatch.setattr(runtime_state, 'source_signature', paused_scan)
    monkeypatch.setattr(runtime_state, 'error_response', lambda request, status, *args, **kw: status)
    asyncio.run(run())
