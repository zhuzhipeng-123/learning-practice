"""Windows-owned local service host; never restart application work automatically."""

import argparse
import json
import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path


def record_event(path, event, **details):
    with path.open('a', encoding='utf-8') as stream:
        stream.write(json.dumps({
            'time': datetime.now(UTC).isoformat(), 'event': event,
            'host_pid': os.getpid(), **details,
        }) + '\n')


def serve(port):
    import msvcrt

    root = Path(__file__).resolve().parents[1]
    runtime = root / '.runtime'
    runtime.mkdir(exist_ok=True)
    events = runtime / f'server-{port}-events.jsonl'
    with (runtime / f'server-{port}.lock').open('a+b') as lock:
        if lock.tell() == 0:
            lock.write(b'\0')
            lock.flush()
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            record_event(events, 'duplicate_host')
            return 1
        record_event(events, 'host_started', port=port)
        try:
            with (
                (runtime / f'server-{port}.log').open('ab', buffering=0) as output,
                (runtime / f'server-{port}-error.log').open('ab', buffering=0) as errors,
            ):
                marker = f'\n--- {datetime.now(UTC).isoformat()} host={os.getpid()} ---\n'.encode()
                output.write(marker)
                errors.write(marker)
                process = subprocess.Popen([
                    sys.executable, '-B', '-m', 'uvicorn', 'app.main:app',
                    '--host', '127.0.0.1', '--port', str(port),
                ], cwd=root, stdout=output, stderr=errors,
                    creationflags=subprocess.CREATE_NO_WINDOW)
                record_event(events, 'server_started', process_pid=process.pid)
                code = process.wait()
                record_event(events, 'server_exited', process_pid=process.pid, exit_code=code)
                return code
        except Exception as error:
            record_event(events, 'host_error', error_type=type(error).__name__, message=str(error))
            raise


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, required=True)
    port = parser.parse_args().port
    if not 1024 <= port <= 65535:
        parser.error('--port must be between 1024 and 65535')
    raise SystemExit(serve(port))
