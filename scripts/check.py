"""Run the same source-checkout checks locally and in CI."""

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('pytest_args', nargs=argparse.REMAINDER,
                        help='arguments after -- are passed to pytest')
    args = parser.parse_args(argv).pytest_args
    if args[:1] == ['--']:
        args = args[1:]
    node = shutil.which('node')
    if not node:
        print('Node.js is required. Install Node.js and put node on PATH.', file=sys.stderr)
        return 2
    scripts = sorted((PROJECT_ROOT / 'tests').glob('browser_*.cjs'))
    if not scripts:
        print('No tests/browser_*.cjs scripts found. Use a source checkout.', file=sys.stderr)
        return 2
    commands = [
        ('Ruff', [sys.executable, '-m', 'ruff', 'check', '.']),
        ('pytest', [sys.executable, '-m', 'pytest', '-q', *args]),
        *((script.name, [node, str(script)]) for script in scripts),
    ]
    for label, command in commands:
        print(f'Checking {label} ...', flush=True)
        try:
            result = subprocess.run(command, cwd=PROJECT_ROOT, check=False)
        except OSError as error:
            print(f'{label} could not start: {error}', file=sys.stderr)
            return 2
        if result.returncode:
            print(f'{label} failed (exit {result.returncode}).', file=sys.stderr)
            return result.returncode
    print(f'All checks passed (Ruff, pytest, {len(scripts)} Node scripts).', flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
