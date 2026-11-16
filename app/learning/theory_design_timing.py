"""One wait budget for a queued wording job and all of its model calls."""
from datetime import UTC, datetime, timedelta
from math import ceil

DESIGN_WAIT = timedelta(minutes=3)
TIMEOUT_CODE = 'design_timeout'
TIMEOUT_MESSAGE = '题意整理超过 3 分钟，可直接按原题作答。'
WAITING = {'queued', 'running'}


def design_deadline(started_at):
    return datetime.fromisoformat(started_at) + DESIGN_WAIT


def design_wait_ms(row, now=None):
    if row['status'] not in WAITING:
        return None
    remaining = design_deadline(row['updated_at']) - (now or datetime.now(UTC))
    return max(0, ceil(remaining.total_seconds() * 1000))
