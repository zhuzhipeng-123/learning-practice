"""Daily life ratings are independent from practice, proficiency and reflections."""
from datetime import UTC, date, datetime, time, timedelta

from app.core.idempotency import IdempotencyConflictError, _load_idempotent, _save_idempotent
from app.storage.ids import new_id
from app.storage.transactions import atomic

FIELDS = ('exercise', 'study', 'life')
LABELS = ('运动', '学习', '生活')


def reminder_day(now, reminder_time='23:00'):
    """A delayed 23:30 trigger still refers to the evening it missed."""
    return now.date() if now.time() >= time.fromisoformat(reminder_time) else now.date() - timedelta(days=1)


def read_checkin(connection, day):
    day = date.fromisoformat(str(day)).isoformat()
    row = connection.execute('SELECT * FROM daily_checkin WHERE activity_date=? ORDER BY revision DESC LIMIT 1', (day,)).fetchone()
    return dict(row) if row else None


def recent_checkins(connection):
    return [dict(row) for row in connection.execute(
        'SELECT c.* FROM daily_checkin c WHERE NOT EXISTS '
        '(SELECT 1 FROM daily_checkin n WHERE n.activity_date=c.activity_date AND n.revision>c.revision) '
        'ORDER BY activity_date DESC LIMIT 60')]


@atomic
def save_checkin(connection, day, scores, note, expected_revision, request_key):
    day = date.fromisoformat(str(day)).isoformat()
    if (set(scores) - {'enjoyment'} != set(FIELDS)
            or any(type(score) is not int or not 0 <= score <= 10 for score in scores.values())
            or not isinstance(note, str) or len(note) > 4000 or '\x00' in note
            or type(expected_revision) is not int or expected_revision < 0
            or not isinstance(request_key, str) or not 1 <= len(request_key) <= 200):
        raise ValueError('运动、学习和生活都需填写 0–10 的整数，备注最多 4000 字')
    note.encode('utf-8')
    payload = {'day': day, 'scores': scores, 'note': note, 'expected_revision': expected_revision}
    saved = _load_idempotent(connection, request_key, 'daily_checkin', payload)
    if saved is not None:
        return saved
    current = read_checkin(connection, day)
    revision = current['revision'] if current else 0
    if expected_revision != revision:
        raise IdempotencyConflictError('当天评分已在其他窗口更新。输入仍保留，请重新读取记录并核对后保存')
    identity, stamp = new_id('checkin'), datetime.now(UTC).isoformat()
    # Old pending requests keep their original score in the receipt hash.
    # Schema 32 still requires a stored value, so carry it forward on later edits.
    legacy_score = scores.get('enjoyment', current['enjoyment'] if current else 0)
    connection.execute(
        'INSERT INTO daily_checkin (id, activity_date, exercise, study, life, enjoyment, '
        'note, revision, saved_at) VALUES (?,?,?,?,?,?,?,?,?)',
        (identity, day, *(scores[k] for k in FIELDS), legacy_score, note, revision + 1, stamp),
    )
    result = {'id': identity, 'activity_date': day, 'revision': revision + 1, 'saved_at': stamp}
    _save_idempotent(connection, request_key, 'daily_checkin', payload, result, stamp)
    return result


def read_reminder(connection):
    row = connection.execute('SELECT reminder_time,revision FROM checkin_reminder WHERE id=1').fetchone()
    return {'time': row['reminder_time'], 'revision': row['revision']} if row else {'time': '23:00', 'revision': 0}


@atomic
def save_reminder(connection, reminder_time, expected_revision, request_key):
    parsed = time.fromisoformat(reminder_time)
    if parsed.strftime('%H:%M') != reminder_time or parsed.tzinfo is not None:
        raise ValueError('请输入24小时制时间，例如23:00')
    payload = {'time': reminder_time, 'expected_revision': expected_revision}
    saved = _load_idempotent(connection, request_key, 'checkin_reminder', payload)
    if saved:
        return saved
    current = read_reminder(connection)
    if type(expected_revision) is not int or expected_revision != current['revision']:
        raise IdempotencyConflictError('提醒时间已在其他页面更新，请刷新后核对')
    stamp = datetime.now(UTC).isoformat()
    result = {'time': reminder_time, 'revision': expected_revision + 1}
    connection.execute('INSERT INTO checkin_reminder VALUES (1,?,?,?) ON CONFLICT(id) DO UPDATE SET '
                       'reminder_time=excluded.reminder_time,revision=excluded.revision,updated_at=excluded.updated_at',
                       (reminder_time, result['revision'], stamp))
    _save_idempotent(connection, request_key, 'checkin_reminder', payload, result, stamp)
    return result
