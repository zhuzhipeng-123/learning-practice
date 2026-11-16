"""Failures in any verification stage must prevent later stages from passing."""

from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts import check


@pytest.fixture
def check_environment(tmp_path, monkeypatch):
    suite = tmp_path / 'tests'
    suite.mkdir()
    for name in ('browser_b.cjs', 'browser_a.cjs'):
        (suite / name).write_text('// synthetic script', encoding='utf-8')
    monkeypatch.setattr(check, 'PROJECT_ROOT', tmp_path)
    monkeypatch.setattr(check.shutil, 'which', lambda _: 'synthetic-node')
    return tmp_path


@pytest.mark.parametrize('stage', ['ruff', 'pytest', 'browser_a.cjs'])
def test_stage_failure_stops_verification(check_environment, monkeypatch, capsys, stage):
    calls = []

    def run(command, **kwargs):
        calls.append(command)
        failed = stage in command or stage == Path(command[-1]).name
        return SimpleNamespace(returncode=7 if failed else 0)

    monkeypatch.setattr(check.subprocess, 'run', run)
    assert check.main([]) == 7
    assert not any(Path(command[-1]).name == 'browser_b.cjs' for command in calls)
    assert 'failed' in capsys.readouterr().err


def test_discovers_scripts_and_forwards_pytest_selection(check_environment, monkeypatch):
    (check_environment / 'tests' / 'browser_future.cjs').write_text('// new check', encoding='utf-8')
    calls = []

    def run(command, **kwargs):
        assert kwargs['cwd'] == check_environment
        calls.append(command)
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(check.subprocess, 'run', run)
    assert check.main(['--', 'tests/test_main.py', '-x']) == 0
    pytest_call = next(command for command in calls if 'pytest' in command)
    assert pytest_call[-2:] == ['tests/test_main.py', '-x']
    scripts = [Path(command[-1]).name for command in calls if command[0] == 'synthetic-node']
    assert scripts == ['browser_a.cjs', 'browser_b.cjs', 'browser_future.cjs']


def test_missing_node_fails_before_running_checks(check_environment, monkeypatch, capsys):
    monkeypatch.setattr(check.shutil, 'which', lambda _: None)
    monkeypatch.setattr(check.subprocess, 'run', lambda *a, **k: pytest.fail('must not start'))
    assert check.main([]) == 2
    assert 'Node.js is required' in capsys.readouterr().err


def test_empty_node_suite_cannot_report_success(tmp_path, monkeypatch):
    monkeypatch.setattr(check, 'PROJECT_ROOT', tmp_path)
    monkeypatch.setattr(check.shutil, 'which', lambda _: 'synthetic-node')
    monkeypatch.setattr(check.subprocess, 'run', lambda *a, **k: pytest.fail('must not start'))
    assert check.main([]) == 2


def test_process_launch_error_reports_failure(check_environment, monkeypatch, capsys):
    def unavailable(*args, **kwargs):
        raise OSError('synthetic launch failure')

    monkeypatch.setattr(check.subprocess, 'run', unavailable)
    assert check.main([]) == 2
    assert 'could not start' in capsys.readouterr().err
