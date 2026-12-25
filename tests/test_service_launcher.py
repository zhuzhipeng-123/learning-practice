"""Exercise the real Windows launcher without opening the learning database."""

import ctypes
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
import venv
from ctypes import wintypes
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(sys.platform != 'win32', reason='Windows WMI launcher')
ROOT = Path(__file__).resolve().parents[1]
POWERSHELL = shutil.which('powershell.exe')


def test_health_prefers_service_identity_and_accepts_legacy_responses():
    script = (ROOT / 'scripts/service.ps1').read_text(encoding='utf-8-sig')
    probe = script[script.index('function Test-Healthy'):script.index('function Write-ServiceEvent')]
    cases = [
        {'status': 'ok', 'service': 'learning-practice'},
        {'status': 'ok', 'phase': 'P0-P6 foundation'},
        {'status': 'ok', 'service': 'other', 'phase': 'P0-P6 foundation'},
        {'status': 'ok', 'service': None, 'phase': 'P0-P6 foundation'},
        {'status': 'error', 'service': 'learning-practice'},
        {'status': 'ok'},
    ]
    command = probe + """
function Invoke-RestMethod { return $item }
foreach ($item in (ConvertFrom-Json '""" + json.dumps(cases) + """')) { Test-Healthy }
"""
    result = subprocess.run([POWERSHELL, '-NoProfile', '-Command', command],
                            capture_output=True, text=True, timeout=10, check=True)
    assert result.stdout.splitlines() == ['True', 'True', 'False', 'False', 'False', 'False']


def eventually(check, timeout=25):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            result = check()
            if result:
                return result
        except (OSError, ValueError):
            pass
        time.sleep(0.1)
    raise AssertionError('condition did not become true')


@pytest.fixture
def launcher(tmp_path, monkeypatch, request):
    root = tmp_path / getattr(request, 'param', 'synthetic checkout 中文')
    scripts = root / 'scripts'
    scripts.mkdir(parents=True)
    for name in ('service.ps1', 'service_host.py'):
        shutil.copy2(ROOT / 'scripts' / name, scripts / name)
    if getattr(request, 'param', '') == 'unknown-state-checkout':
        path = scripts / 'service.ps1'
        text = path.read_text(encoding='utf-8-sig')
        shim = r"""function Get-NetTCPConnection {
    param([int]$LocalPort, [string]$State)
    if ($State -eq 'Listen') { return }
    NetTCPIP\Get-NetTCPConnection -LocalPort $LocalPort -ErrorAction SilentlyContinue | ForEach-Object {
        [pscustomobject]@{ State=0; RemotePort=$_.RemotePort; OwningProcess=$_.OwningProcess }
    }
}
"""
        path.write_text(text.replace("$ErrorActionPreference = 'Stop'", shim + "\n$ErrorActionPreference = 'Stop'"), encoding='utf-8-sig')
    venv.EnvBuilder(with_pip=False).create(root / '.venv')
    # This stdlib-only stand-in exercises process ownership, not application logic.
    (root / 'uvicorn.py').write_text('''
import json, os, sys
from http.server import BaseHTTPRequestHandler, HTTPServer
port = int(sys.argv[sys.argv.index('--port') + 1])
class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps({
            'status':'ok', 'phase':'P0-P6 foundation',
            'data_dir':os.environ.get('LEARNING_DATA_DIR'),
            'unicode':os.environ.get('SERVICE_TEST_UNICODE'),
            'secret_loaded':os.environ.get('AGNES_API_KEY') == 'synthetic-secret',
            'pid':os.getpid(),
        }).encode())
    def do_POST(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'ok')
        self.wfile.flush()
        os._exit(23)
print('synthetic server started', flush=True)
HTTPServer(('127.0.0.1', port), Handler).serve_forever()
''', encoding='utf-8')
    monkeypatch.setenv('LEARNING_DATA_DIR', str(tmp_path / 'synthetic data 中文'))
    monkeypatch.setenv('SERVICE_TEST_UNICODE', '隔离环境')
    monkeypatch.setenv('AGNES_API_KEY', 'synthetic-secret')
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]

    def command(action):
        return [POWERSHELL, '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File',
                str(scripts / 'service.ps1'), '-Action', action, '-Port', str(port), '-NoBrowser']

    def run(action):
        return subprocess.run(command(action), capture_output=True, timeout=35, check=False)

    def health():
        with urllib.request.urlopen(f'http://127.0.0.1:{port}/health', timeout=2) as response:
            return json.load(response)

    def events():
        path = root / '.runtime' / f'server-{port}-events.jsonl'
        return [json.loads(line.lstrip('\ufeff')) for line in
                path.read_text(encoding='utf-8-sig').splitlines() if line.strip()] if path.exists() else []

    yield root, port, command, run, health, events
    run('Stop')
    # Wait for the host to collect the child exit and release files before tmp cleanup.
    if any(event['event'] == 'server_started' for event in events()):
        eventually(lambda: sum(e['event'] == 'server_exited' for e in events()) ==
                   sum(e['event'] == 'server_started' for e in events()))


def test_caller_job_can_end_without_stopping_service(launcher):
    root, port, command, run, health, events = launcher
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateJobObjectW.restype = wintypes.HANDLE
    kernel.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int,
                                               ctypes.c_void_p, wintypes.DWORD]
    kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    kernel.IsProcessInJob.argtypes = [wintypes.HANDLE, wintypes.HANDLE,
                                      ctypes.POINTER(wintypes.BOOL)]
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    job = kernel.CreateJobObjectW(None, None)
    assert job
    # JOBOBJECT_EXTENDED_LIMIT_INFORMATION: LimitFlags follows two LARGE_INTEGERs.
    limits = ctypes.create_string_buffer(144)
    ctypes.c_uint32.from_buffer(limits, 16).value = 0x2000  # KILL_ON_JOB_CLOSE
    assert kernel.SetInformationJobObject(job, 9, limits, len(limits))
    gate, ready = root / 'gate', root / 'ready'
    wrapper = root / 'caller.ps1'
    wrapper.write_text('''param($Gate, $Ready, $Launcher, $Port)
while (-not (Test-Path -LiteralPath $Gate)) { Start-Sleep -Milliseconds 50 }
& $Launcher -Action Start -Port $Port -NoBrowser
if (-not $?) { exit 1 }
[IO.File]::WriteAllText($Ready, 'ready')
while ($true) { Start-Sleep -Seconds 1 }
''', encoding='utf-8-sig')
    caller = subprocess.Popen([POWERSHELL, '-NoProfile', '-ExecutionPolicy', 'Bypass',
                               '-File', str(wrapper), str(gate), str(ready), command('Start')[5],
                               str(port)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        assert kernel.AssignProcessToJobObject(job, wintypes.HANDLE(int(caller._handle)))
        gate.touch()
        eventually(ready.exists)
        initial = health()
        assert initial['unicode'] == '隔离环境'
        assert initial['secret_loaded']
        assert initial['data_dir'] == os.environ['LEARNING_DATA_DIR']
        server = kernel.OpenProcess(0x1000, False, initial['pid'])
        try:
            member = wintypes.BOOL()
            assert kernel.IsProcessInJob(server, job, ctypes.byref(member))
            assert not member.value
        finally:
            kernel.CloseHandle(server)
        assert caller.poll() is None
        kernel.CloseHandle(job)
        job = None
        caller.wait(timeout=5)
        assert health()['pid'] == initial['pid']
        assert run('Start').returncode == 0
        assert run('Status').returncode == 0
        assert health()['pid'] == initial['pid']
        assert sum(event['event'] == 'server_started' for event in events()) == 1
        assert not (root / 'data').exists()
    finally:
        if job:
            kernel.CloseHandle(job)
        if caller.poll() is None:
            caller.kill()
        caller.wait(timeout=5)


def test_native_exit_is_recorded_and_logs_are_retained(launcher):
    root, port, _command, run, health, events = launcher
    assert run('Start').returncode == 0
    first_pid = health()['pid']
    request = urllib.request.Request(f'http://127.0.0.1:{port}/exit', data=b'', method='POST')
    # Native exit can reset the socket before its normal HTTP close.
    try:
        with urllib.request.urlopen(request, timeout=3) as response:
            assert response.status == 200
    except ConnectionResetError:
        pass
    exit_event = eventually(lambda: next((e for e in events() if e['event'] == 'server_exited'), None))
    assert exit_event['exit_code'] == 23
    assert run('Status').returncode != 0
    assert run('Start').returncode == 0
    assert health()['pid'] != first_pid
    assert run('Stop').returncode == 0
    eventually(lambda: sum(e['event'] == 'server_exited' for e in events()) == 2)
    assert any(e['event'] == 'stop_requested' for e in events())
    assert (root / '.runtime' / f'server-{port}.log').read_text().count('synthetic server started') == 2
    for path in (root / '.runtime').iterdir():
        if path.suffix in {'.log', '.jsonl'}:
            assert 'synthetic-secret' not in path.read_text(encoding='utf-8-sig')


def test_duplicate_host_is_rejected(launcher):
    root, port, _command, run, health, events = launcher
    assert run('Start').returncode == 0
    original = health()['pid']
    duplicate = subprocess.run([str(root / '.venv/Scripts/python.exe'), '-B',
                                str(root / 'scripts/service_host.py'), '--port', str(port)],
                               capture_output=True, timeout=5, check=False)
    assert duplicate.returncode == 1
    assert health()['pid'] == original
    assert any(event['event'] == 'duplicate_host' for event in events())
    assert sum(event['event'] == 'server_started' for event in events()) == 1


def test_stop_can_be_followed_by_immediate_start(launcher):
    _root, _port, _command, run, health, events = launcher
    assert run('Start').returncode == 0
    first = health()['pid']
    assert run('Stop').returncode == 0
    assert run('Start').returncode == 0
    assert health()['pid'] != first
    assert sum(event['event'] == 'server_started' for event in events()) == 2


@pytest.mark.parametrize('launcher', ['synthetic-checkout'], indirect=True)
def test_checkout_path_without_spaces_is_recognized(launcher):
    _root, _port, _command, run, health, _events = launcher
    assert run('Start').returncode == 0
    assert health()['status'] == 'ok'
    assert run('Status').returncode == 0
    assert run('Stop').returncode == 0


def test_foreign_port_is_never_stopped(launcher):
    root, port, _command, run, _health, events = launcher
    foreign = subprocess.Popen([sys.executable, '-m', 'http.server', str(port), '--bind',
                                '127.0.0.1', '--directory', str(root)],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        def reachable():
            with socket.create_connection(('127.0.0.1', port), timeout=1):
                return True
        eventually(reachable)
        assert run('Start').returncode != 0
        assert run('Stop').returncode != 0
        assert foreign.poll() is None
        assert not events()
    finally:
        foreign.terminate()
        foreign.wait(timeout=5)


@pytest.mark.parametrize('launcher', ['unknown-state-checkout'], indirect=True)
def test_unknown_tcp_state_reuses_own_service_and_refuses_foreign_owner(launcher):
    root, port, _command, run, health, events = launcher
    assert run('Start').returncode == 0
    original = health()['pid']
    assert run('Start').returncode == 0
    assert run('Status').returncode == 0
    assert health()['pid'] == original
    assert sum(e['event'] == 'server_started' for e in events()) == 1
    assert run('Stop').returncode == 0
    eventually(lambda: sum(e['event'] == 'server_exited' for e in events()) == 1)
    before = events()
    foreign = subprocess.Popen([sys.executable, '-m', 'http.server', str(port), '--bind',
                                '127.0.0.1', '--directory', str(root)],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        def reachable():
            with socket.create_connection(('127.0.0.1', port), timeout=1):
                return True
        eventually(reachable)
        assert run('Start').returncode != 0
        assert run('Stop').returncode != 0
        assert foreign.poll() is None and events() == before
    finally:
        foreign.terminate()
        foreign.wait(timeout=5)


def test_junction_entry_reuses_canonical_project_service(launcher):
    root, _port, command, run, health, _events = launcher
    alias = root.with_name('legacy entry 中文')
    env = {**os.environ, 'JUNCTION_ENTRY': str(alias), 'JUNCTION_TARGET': str(root)}
    created = subprocess.run([POWERSHELL, '-NoProfile', '-Command',
                              'New-Item -ItemType Junction -Path $env:JUNCTION_ENTRY -Target $env:JUNCTION_TARGET'],
                             env=env, capture_output=True, timeout=10, check=False)
    assert created.returncode == 0, created.stderr

    def through_alias(action):
        args = command(action)
        args[5] = str(alias / 'scripts/service.ps1')
        return subprocess.run(args, capture_output=True, timeout=35, check=False)

    try:
        assert run('Start').returncode == 0
        original = health()['pid']
        assert through_alias('Status').returncode == 0
        assert through_alias('Start').returncode == 0
        assert health()['pid'] == original
        assert through_alias('Stop').returncode == 0
        assert run('Status').returncode != 0
        assert through_alias('Start').returncode == 0
        assert run('Status').returncode == 0
    finally:
        alias.rmdir()
