"""Report local archive and verification status without extracting a backup."""
import json
import re
import zipfile
from datetime import UTC, datetime

from app.core.exports import MAX_MANIFEST_BYTES, theory_progress_digest

LEARNING_COUNTS = ('question_version', 'attempt', 'evaluation', 'answer_exposure', 'valid_review_pass',
                   'reflection', 'daily_checkin', 'theory_task_design', 'theory_attempt_state')
RECEIPT = 'latest-verified.json'


def latest_archive(root):
    archives = [(path.stat().st_mtime_ns, path) for path in (root / 'backups').glob('learning-export-*.zip')]
    return max(archives, default=(0, None))[1]


def archive_identity(archive):
    info = archive.stat()
    return {'name': archive.name, 'size': info.st_size, 'mtime': info.st_mtime_ns}


def record_verification(archive, identity):
    if archive_identity(archive) != identity:
        return
    receipt = archive.parent / RECEIPT
    temporary = receipt.with_suffix('.tmp')
    temporary.write_text(json.dumps({'archive': identity, 'at': datetime.now(UTC).isoformat()}), encoding='utf-8')
    temporary.replace(receipt)


def _compare_records(database, archive, backup_at):
    try:
        with zipfile.ZipFile(archive) as exported:
            if exported.getinfo('manifest.json').file_size > MAX_MANIFEST_BYTES:
                return 'unknown'
            manifest = json.loads(exported.read('manifest.json'))
            saved, saved_progress = manifest['counts'], manifest['theory_progress_sha256']
        if not isinstance(saved_progress, str) or not re.fullmatch(r'[0-9a-f]{64}', saved_progress):
            return 'unknown'
        if any(type(saved.get(table)) is not int for table in LEARNING_COUNTS):
            return 'unknown'
    except (OSError, KeyError, TypeError, ValueError, AttributeError, RuntimeError, zipfile.BadZipFile):
        return 'unknown'
    current = {table: database.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]
               for table in LEARNING_COUNTS}
    submitted_later = database.execute(
        'SELECT 1 FROM attempt WHERE julianday(submitted_at)>julianday(?) LIMIT 1', (backup_at,),
    ).fetchone()
    if submitted_later or any(current[table] > saved[table] for table in LEARNING_COUNTS):
        return 'new_records'
    if current != {table: saved[table] for table in LEARNING_COUNTS}:
        return 'changed_counts'
    return 'same_counts' if theory_progress_digest(database) == saved_progress else 'new_records'


def backup_status(database, root):
    state = {'backup_at': None, 'verified_at': None, 'verified_latest': False, 'records': 'no_backup'}
    try:
        archive = latest_archive(root)
        if archive is None:
            return state
        identity = archive_identity(archive)
        backup_at = datetime.fromtimestamp(identity['mtime'] / 1e9, UTC).isoformat()
        state.update(backup_at=backup_at, records=_compare_records(database, archive, backup_at))
        receipt = json.loads((archive.parent / RECEIPT).read_text(encoding='utf-8'))
        state.update(verified_at=receipt['at'], verified_latest=receipt['archive'] == identity)
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return state
