import json
import subprocess
import sys

import pytest

from app.adapters.lark_cli import (
    LarkCliClient,
    LarkCliPermissionError,
    LarkCliResponseError,
    _run_bounded,
)


def completed(payload: dict, return_code: int = 0) -> subprocess.CompletedProcess[bytes]:
    return subprocess.CompletedProcess(
        args=["lark-cli"],
        returncode=return_code,
        stdout=json.dumps(payload).encode(),
        stderr=b"",
    )


def test_run_read_returns_data(monkeypatch: pytest.MonkeyPatch) -> None:
    result = completed({"ok": True, "identity": "bot", "data": {"revision_id": 1}})
    monkeypatch.setattr('app.adapters.lark_cli._run_bounded', lambda *args, **kwargs: result)

    response = LarkCliClient().run_read(["api", "GET", "/example"])

    assert response.identity == "bot"
    assert response.data == {"revision_id": 1}


def test_inner_permission_code_is_not_treated_as_network(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    payload = {
        "ok": False,
        "error": {
            "type": "network",
            "subtype": "transport",
            "code": 400,
            "message": 'HTTP 400: {"code":99991672,"msg":"Access denied"}',
        },
    }
    monkeypatch.setattr('app.adapters.lark_cli._run_bounded', lambda *args, **kwargs: completed(payload, 4))

    with pytest.raises(LarkCliPermissionError):
        LarkCliClient().run_read(["docs", "+media-download", "--token", "safe"])


def test_rejects_unapproved_command_group() -> None:
    with pytest.raises(ValueError):
        LarkCliClient().run_read(["calendar", "list"])


def test_rejects_oversized_output(monkeypatch: pytest.MonkeyPatch) -> None:
    result = subprocess.CompletedProcess(
        args=["lark-cli"],
        returncode=0,
        stdout=b"x" * 11,
        stderr=b"",
    )
    monkeypatch.setattr('app.adapters.lark_cli._run_bounded', lambda *args, **kwargs: result)

    with pytest.raises(LarkCliResponseError):
        LarkCliClient(max_output_bytes=10).run_read(["auth", "status"])


@pytest.mark.parametrize(('stream', 'script'), [
    ('stdout', "import os; os.write(1,b'x'*200000)"),
    ('stderr', "import os; os.write(2,b'x'*200000)"),
])
def test_bounded_runner_stops_real_process_when_one_stream_exceeds_limit(stream, script):
    with pytest.raises(LarkCliResponseError, match=stream):
        _run_bounded([sys.executable, '-c', script], None, 2, 1024)


def test_bounded_runner_drains_both_streams_without_deadlock():
    script = "import os; [os.write(fd,b'x'*2048) for _ in range(20) for fd in (1,2)]"
    result = _run_bounded([sys.executable, '-c', script], None, 3, 100000)
    assert result.returncode == 0
    assert len(result.stdout) == len(result.stderr) == 40960


def test_bounded_runner_times_out_and_preserves_utf8_boundaries():
    with pytest.raises(subprocess.TimeoutExpired):
        _run_bounded([sys.executable, '-c', 'import time; time.sleep(5)'], None, 0.1, 1024)
    result = _run_bounded([sys.executable, '-c',
                           "import os; os.write(1,bytes.fromhex('e5ada6e4b9a0e5ae8ce68890'))"],
                          None, 2, 1024)
    assert result.stdout.decode('utf-8').strip() == '学习完成'


def test_bounded_runner_stops_oversized_download_while_writer_is_running(tmp_path, monkeypatch):
    monkeypatch.setattr('app.adapters.lark_cli.MAX_MEDIA_BYTES', 2_000_000)
    script = ("from pathlib import Path; import time; "
              "file=Path('image.bin').open('wb'); "
              "[(file.write(b'x'*1_000_000),file.flush(),time.sleep(.02)) for _ in range(20)]; "
              "Path('finished').write_text('yes')")
    with pytest.raises(LarkCliResponseError, match='download'):
        _run_bounded([sys.executable, '-c', script], tmp_path, 5, 1024,
                     watched_directory=tmp_path)
    assert not (tmp_path / 'finished').exists()


def test_media_download_watches_its_output_directory(monkeypatch, tmp_path):
    def fake_runner(command, work_directory, timeout, max_output, **kwargs):
        assert command[0] == sys.executable
        assert work_directory == tmp_path
        assert kwargs['watched_directory'] == tmp_path
        return completed({'ok': True, 'identity': 'bot', 'data': {}})

    monkeypatch.setattr('app.adapters.lark_cli._run_bounded', fake_runner)
    result = LarkCliClient(executable=sys.executable).download_media('safe', tmp_path / 'image.bin', 'bot')
    assert result.identity == 'bot'


def test_watcher_failure_stops_download_process(monkeypatch, tmp_path):
    processes = []
    original_popen = subprocess.Popen

    def tracked_popen(*args, **kwargs):
        process = original_popen(*args, **kwargs)
        processes.append(process)
        return process

    def unreadable_directory(_):
        raise PermissionError('synthetic locked download directory')

    monkeypatch.setattr('app.adapters.lark_cli.subprocess.Popen', tracked_popen)
    monkeypatch.setattr('app.adapters.lark_cli._directory_bytes', unreadable_directory)
    try:
        with pytest.raises(PermissionError):
            _run_bounded([sys.executable, '-c', 'import time; time.sleep(5)'], tmp_path, 2, 1024,
                         watched_directory=tmp_path)
        assert processes[0].poll() is not None
    finally:
        for process in processes:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=2)
