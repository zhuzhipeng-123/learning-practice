"""Immutable content-addressed private assets owned by persisted plugin records."""

import hashlib
import os
import re
from datetime import UTC, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile

from app.core.ownership import OwnershipError, ownership_snapshots, safe_relative_path
from app.storage.ids import new_id
from app.storage.transactions import transaction

MAX_ASSET_BYTES = 20 * 1024 * 1024


def data_root(connection):
    return Path(connection.execute('PRAGMA database_list').fetchone()[2]).parent.resolve()


def asset_path(root, relative_path):
    if not safe_relative_path(relative_path):
        raise OwnershipError('invalid asset path')
    candidate = root / relative_path
    if not candidate.resolve().is_relative_to(root.resolve()):
        raise OwnershipError('asset path escapes data directory')
    for parent in (candidate, *candidate.parents):
        if parent == root:
            break
        if parent.is_symlink() or parent.is_junction():
            raise OwnershipError('asset path contains a link or reparse point')
    return candidate


def asset_inventory(connection):
    snapshots = ownership_snapshots(connection)
    result = {}
    for row in connection.execute('SELECT plugin_id,relative_path,sha256,byte_size,kind FROM plugin_asset'):
        plugin_id, relative, digest, size, kind = row
        snapshot = snapshots.get(plugin_id)
        if (snapshot is None or not safe_relative_path(relative) or not isinstance(digest, str)
                or not re.fullmatch(r'[0-9a-f]{64}', digest) or type(size) is not int or size < 0 or kind != 'resume'
                or not any(relative.startswith(prefix + '/') for prefix in snapshot['asset_prefixes'])):
            raise OwnershipError('invalid registered asset metadata or ownership')
        if any(relative.casefold() == existing.casefold() for existing in result):
            raise OwnershipError('case-insensitive asset path collision')
        result[relative] = {'sha256': digest, 'byte_size': size, 'kind': kind}
    return result


def register_asset_bytes(connection, plugin_id, content, *, prefix=None, suffix='.pdf', kind='resume'):
    """The importing workflow freezes bytes first; this command never rereads a source path."""
    if not isinstance(content, bytes) or len(content) > MAX_ASSET_BYTES:
        raise OwnershipError('asset must be frozen bytes within the 20 MiB limit')
    if kind != 'resume' or not isinstance(suffix, str) or not re.fullmatch(r'\.[a-z0-9]{1,10}', suffix):
        raise OwnershipError('unsupported asset kind or suffix')
    snapshot = ownership_snapshots(connection).get(plugin_id)
    prefix = prefix or f'{plugin_id}/assets'
    if snapshot is None or prefix not in snapshot['asset_prefixes']:
        raise OwnershipError('plugin has not registered this asset prefix')
    digest = hashlib.sha256(content).hexdigest()
    relative = f'{prefix}/{digest}{suffix}'
    destination = asset_path(data_root(connection), relative)
    destination.parent.mkdir(parents=True, exist_ok=True)
    staged = None
    try:
        with NamedTemporaryFile(dir=destination.parent, prefix='asset-', suffix='.tmp', delete=False) as handle:
            staged = Path(handle.name)
            handle.write(content)
        try:
            os.link(staged, destination)  # Atomic create-without-replacement on supported local filesystems.
        except FileExistsError:
            valid = False
            if destination.is_file():
                with destination.open('rb') as existing:
                    valid = hashlib.file_digest(existing, 'sha256').hexdigest() == digest
            if not valid:
                raise OwnershipError('existing immutable asset bytes do not match their digest') from None
        with transaction(connection):
            row = connection.execute('SELECT * FROM plugin_asset WHERE relative_path=?', (relative,)).fetchone()
            if row:
                if (row['plugin_id'], row['sha256'], row['byte_size'], row['kind']) != (plugin_id, digest, len(content), kind):
                    raise OwnershipError('existing registered asset metadata conflicts with frozen bytes')
                return row['id']
            asset_id = new_id('asset')
            connection.execute('INSERT INTO plugin_asset VALUES (?,?,?,?,?,?,?)',
                               (asset_id, plugin_id, relative, digest, len(content), kind, datetime.now(UTC).isoformat()))
            return asset_id
    finally:
        if staged is not None:
            staged.unlink(missing_ok=True)
