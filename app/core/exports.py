import hashlib
import json
import re
import sqlite3
import stat
import zipfile
from contextlib import closing
from pathlib import Path, PureWindowsPath
from tempfile import TemporaryDirectory

from app.core.assets import asset_inventory, asset_path, data_root
from app.core.ownership import OwnershipError, owned_table_counts, safe_relative_path
from app.learning.materials import material_closure, normalize_material
from app.storage.database import backup_database
from app.storage.migrations import CURRENT_VERSION
from app.storage.ownership_schema import CURRENT_REQUIRED_TABLES


class ExportError(RuntimeError):
    """An export or restore verification failed."""


FACT_TABLES = ("question", "question_version", "task", "attempt", "evaluation", "review_round", "valid_review_pass",
               "reflection", "interview_session", "interview_turn", "interview_derivation", "free_practice_batch", "reference_correction",
               "reference_verification", "reference_correction_history", "theory_task_design", "theory_attempt_state")
FORMAT_VERSION = 2
MAX_ARCHIVE_ENTRIES = 10_000
MAX_EXTRACTED_BYTES = 1_000_000_000
MAX_MANIFEST_BYTES = 8_000_000


def theory_progress_digest(connection):
    """Fingerprint saved part revisions from the same SQLite snapshot as the archive."""
    digest = hashlib.sha256()
    for row in connection.execute('SELECT attempt_id,revision FROM theory_attempt_state ORDER BY attempt_id'):
        digest.update(json.dumps(tuple(row), separators=(',', ':')).encode())
        digest.update(b'\n')
    return digest.hexdigest()


def export_learning_data(connection, destination: Path, media_directory: Path) -> Path:
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination.parent, prefix="export-") as temporary:
        database_path = Path(temporary) / "learning.db"
        backup_database(connection, database_path)
        media, media_bytes = _media_manifest(media_directory)
        try:
            with closing(sqlite3.connect(database_path)) as backup:
                version = backup.execute('SELECT MAX(version) FROM schema_version').fetchone()[0]
                if version != CURRENT_VERSION:
                    raise ExportError('unsupported backup version; use matching historical code')
                counts = owned_table_counts(backup, CURRENT_REQUIRED_TABLES)
                progress_digest = theory_progress_digest(backup)
                assets = asset_inventory(backup)
                _validate_required_media(backup, media)
        except (OwnershipError, sqlite3.Error, ValueError, TypeError) as error:
            raise ExportError('saved data ownership could not be verified') from error
        files = {f'media/{name}': {'sha256': digest, 'byte_size': (media_directory / name).stat().st_size,
                                 'kind': 'media'} for name, digest in media.items()}
        root = data_root(connection)
        asset_bytes = 0
        for relative, metadata in assets.items():
            if relative in files:
                raise ExportError('asset paths overlap archived media')
            try:
                path = asset_path(root, relative)
                if not path.is_file() or path.stat().st_size != metadata['byte_size'] or _file_hash(path) != metadata['sha256']:
                    raise ExportError('registered asset is missing or its bytes do not match')
            except (OwnershipError, OSError, ValueError) as error:
                raise ExportError('registered asset is missing or unsafe') from error
            files[relative] = metadata
            asset_bytes += metadata['byte_size']
        manifest = {'format_version': FORMAT_VERSION, 'schema_version': version,
                    'database_sha256': _file_hash(database_path), 'files': files, 'counts': counts,
                    'theory_progress_sha256': progress_digest}
        manifest_bytes = json.dumps(manifest, ensure_ascii=False).encode('utf-8')
        _check_manifest_size(len(manifest_bytes))
        _check_capacity(len(files) + 2, database_path.stat().st_size + len(manifest_bytes) + media_bytes + asset_bytes)
        staged = Path(temporary) / "export.zip"
        with zipfile.ZipFile(staged, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.write(database_path, "learning.db")
            archive.writestr("manifest.json", manifest_bytes)
            for relative_path in media:
                file = media_directory / relative_path
                archive.write(file, f"media/{relative_path}")
            for relative in assets:
                archive.write(asset_path(root, relative), relative)
        verify_export(staged, Path(temporary) / 'verification')
        staged.replace(destination)
    return destination


def verify_export(archive_path: Path, extraction_directory: Path) -> dict[str, int]:
    extraction_directory.mkdir(parents=True, exist_ok=True)
    try:
        with TemporaryDirectory(dir=extraction_directory, prefix="verify-") as temporary:
            root = Path(temporary)
            with zipfile.ZipFile(archive_path) as archive:
                _reject_unsafe_paths(archive)
                names = set(archive.namelist())
                if not {"learning.db", "manifest.json"} <= names:
                    raise ExportError("archive is missing database or manifest")
                _check_manifest_size(archive.getinfo('manifest.json').file_size)
                manifest = json.loads(archive.read("manifest.json"))
                _validate_manifest(manifest, names)
                database_path = Path(archive.extract('learning.db', root))
                if _file_hash(database_path) != manifest["database_sha256"]:
                    raise ExportError("database hash mismatch")
                count = _verify_database(database_path, manifest)
                for relative_path, expected in manifest['files'].items():
                    if archive.getinfo(relative_path).file_size != expected['byte_size']:
                        raise ExportError('file byte size mismatch')
                    with archive.open(relative_path) as member:
                        if _stream_hash(member) != expected['sha256']:
                            raise ExportError(f"{expected['kind']} hash mismatch")
                return {'question_count': count,
                        'media_count': sum(item['kind'] == 'media' for item in manifest['files'].values()),
                        'asset_count': sum(item['kind'] == 'resume' for item in manifest['files'].values())}
    except (OSError, sqlite3.Error, zipfile.BadZipFile, ValueError, KeyError, TypeError, OwnershipError) as error:
        raise ExportError("archive could not be verified: " + type(error).__name__) from error


def _verify_database(database_path, manifest):
    with closing(sqlite3.connect(database_path.as_uri() + "?mode=ro", uri=True)) as restored:
        if restored.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise ExportError("database integrity check failed")
        if restored.execute("PRAGMA foreign_key_check").fetchall():
            raise ExportError("restored database has foreign key violations")
        version = restored.execute("SELECT MAX(version) FROM schema_version").fetchone()[0]
        if version != manifest['schema_version'] or version != CURRENT_VERSION:
            raise ExportError('unsupported backup version; use matching historical code')
        counts = owned_table_counts(restored, CURRENT_REQUIRED_TABLES)
        if counts != manifest['counts']:
            raise ExportError('learning record counts do not match saved ownership and manifest')
        if theory_progress_digest(restored) != manifest['theory_progress_sha256']:
            raise ExportError('theory progress does not match the manifest')
        assets = asset_inventory(restored)
        archived_assets = {name: value for name, value in manifest['files'].items() if value['kind'] == 'resume'}
        if assets != archived_assets:
            raise ExportError('registered assets do not match manifest files')
        media = {name.removeprefix('media/'): value['sha256'] for name, value in manifest['files'].items()
                 if value['kind'] == 'media'}
        _validate_required_media(restored, media)
        return restored.execute("SELECT count(*) FROM question").fetchone()[0]


def _validate_manifest(manifest, names):
    if not isinstance(manifest, dict):
        raise ExportError("invalid manifest")
    if manifest.get('format_version') != FORMAT_VERSION or type(manifest.get('format_version')) is not int:
        raise ExportError('unsupported backup version; use matching historical code')
    digest = manifest.get('database_sha256')
    if not isinstance(digest, str) or len(digest) != 64 or any(char not in '0123456789abcdef' for char in digest):
        raise ExportError('database hash missing or invalid')
    version = manifest.get('schema_version')
    if type(version) is not int or version != CURRENT_VERSION:
        raise ExportError('unsupported backup version; use matching historical code')
    if set(manifest) != {'format_version', 'schema_version', 'database_sha256', 'counts', 'files',
                         'theory_progress_sha256'}:
        raise ExportError('invalid manifest fields or counts')
    progress = manifest['theory_progress_sha256']
    if not isinstance(progress, str) or not re.fullmatch(r'[0-9a-f]{64}', progress):
        raise ExportError('invalid theory progress hash')
    counts = manifest.get('counts')
    if not isinstance(counts, dict) or not (set(FACT_TABLES) | {'plugin_registry', 'plugin_asset'}) <= counts.keys():
        raise ExportError('learning record counts missing or invalid')
    if any(not isinstance(table, str) or not re.fullmatch(r'[a-z][a-z0-9_]{0,62}', table)
           or type(value) is not int or value < 0 for table, value in counts.items()):
        raise ExportError('learning record counts missing or invalid')
    if not isinstance(manifest['files'], dict):
        raise ExportError('invalid file manifest')
    for relative_path, metadata in manifest['files'].items():
        if (not _safe_path(relative_path) or not isinstance(metadata, dict)
                or set(metadata) != {'sha256', 'byte_size', 'kind'}
                or not isinstance(metadata.get('sha256'), str)
                or not re.fullmatch('[0-9a-f]{64}', metadata['sha256'])
                or type(metadata.get('byte_size')) is not int or metadata['byte_size'] < 0
                or metadata.get('kind') not in {'media', 'resume'}
                or (metadata['kind'] == 'media' and not relative_path.startswith('media/'))):
            raise ExportError('invalid file manifest entry')
        if relative_path not in names:
            raise ExportError('archive is missing a referenced file')
    expected_names = {'learning.db', 'manifest.json'} | set(manifest['files'])
    if names != expected_names:
        raise ExportError('archive contains unlisted files')


def _validate_required_media(connection, media):
    """Check the frozen database's full closure, including retired versions."""
    tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    groups = []
    if 'version_resources' in tables:
        groups.extend(json.loads(row[0]) for row in connection.execute('SELECT materials_json FROM version_resources'))
    if 'parser_candidate' in tables:
        groups.extend(json.loads(row[0]).get('materials', []) for row in connection.execute('SELECT draft_json FROM parser_candidate'))
    for items in groups:
        _validate_material_structure(items)
        for item in material_closure(items):
            if item.get('status') != 'complete' or item.get('kind') not in {'media', 'sheet'}:
                continue
            path, digest = item.get('path'), item.get('sha256')
            if not _safe_path(path) or path not in media:
                raise ExportError('数据库引用的已归档附件缺失，备份未通过完整性检查')
            if not digest or media[path] != digest:
                raise ExportError('数据库引用的附件哈希不匹配，备份未通过完整性检查')


def _validate_material_structure(items):
    """Reject broken links inside ordered-v1/table material graphs."""
    if not isinstance(items, list):
        raise ExportError('结构化素材不是有效列表，备份未通过完整性检查')
    records = list(material_closure(items))
    index = {}
    for item in records:
        block_id, role = item.get('block_id'), item.get('role')
        if not block_id:
            continue
        key = (role, str(block_id))
        if key in index and index[key].get('kind') != item.get('kind'):
            raise ExportError('结构化素材存在冲突的块标识，备份未通过完整性检查')
        index[key] = item
    for item in records:
        if item.get('kind') == 'ordered_content':
            _validate_ordered(item, index)
        if item.get('kind') == 'table':
            _validate_table_hash(item)
            _validate_grid(item, index)
        if item.get('kind') == 'sheet' and item.get('status') == 'complete':
            normalized = normalize_material(item)
            _validate_grid(normalized, index)
            _validate_sheet_archive(normalized)


def _validate_ordered(item, index):
    role, nodes = item.get('role'), item.get('nodes')
    if role not in {'prompt', 'reference'} or not isinstance(nodes, list):
        raise ExportError('有序素材缺少题干/参考归属，备份未通过完整性检查')
    encoded = json.dumps(nodes, ensure_ascii=False, sort_keys=True).encode('utf-8')
    if item.get('sha256') != hashlib.sha256(encoded).hexdigest():
        raise ExportError('有序素材哈希不匹配，备份未通过完整性检查')
    for node in nodes:
        if not isinstance(node, dict) or node.get('kind') not in {'text', 'code', 'media', 'sheet', 'table'}:
            raise ExportError('有序素材包含不支持的节点，备份未通过完整性检查')
        if node['kind'] in {'text', 'code'}:
            if not isinstance(node.get('text'), str):
                raise ExportError('有序文字节点不完整，备份未通过完整性检查')
            continue
        resource = index.get((role, str(node.get('block_id'))))
        if resource is None or resource.get('kind') != node['kind']:
            raise ExportError('有序素材引用的附件不存在，备份未通过完整性检查')


def _validate_table_hash(item):
    if item.get('status') != 'complete':
        return
    structure = item.get('structure')
    if not isinstance(structure, dict):
        raise ExportError('表格结构不完整，备份未通过完整性检查')
    encoded = json.dumps(structure, ensure_ascii=False, sort_keys=True).encode('utf-8')
    if item.get('sha256') != hashlib.sha256(encoded).hexdigest():
        raise ExportError('表格结构哈希不匹配，备份未通过完整性检查')


def _validate_sheet_archive(item):
    text = item.get('text')
    if not isinstance(text, str) or item.get('sha256') != hashlib.sha256(text.encode('utf-8')).hexdigest():
        raise ExportError('Sheets 文本哈希不匹配，备份未通过完整性检查')
    expected = normalize_material({'kind': 'sheet', 'text': text})['structure']
    structure = item.get('structure')
    if any(structure.get(key) != expected[key] for key in ('schema', 'rows', 'columns', 'cells')):
        raise ExportError('Sheets 结构与归档 CSV 不一致，备份未通过完整性检查')


def _validate_grid(item, index):
    structure = item.get('structure')
    if item.get('status') != 'complete' or not isinstance(structure, dict):
        return
    if structure.get('schema') != 'grid-v1':
        raise ExportError('表格结构版本无效，备份未通过完整性检查')
    try:
        rows, columns = int(structure.get('rows')), int(structure.get('columns'))
    except (TypeError, ValueError):
        raise ExportError('表格行列无效，备份未通过完整性检查') from None
    if rows < 0 or columns < 0 or not isinstance(structure.get('cells'), list):
        raise ExportError('表格行列无效，备份未通过完整性检查')
    cells = structure['cells']
    if cells and isinstance(cells[0], list):
        if len(cells) != rows or any(len(row) != columns for row in cells):
            raise ExportError('表格单元格数量不完整，备份未通过完整性检查')
    else:
        coordinates = set()
        for cell in cells:
            if not isinstance(cell, dict):
                raise ExportError('表格单元格结构无效，备份未通过完整性检查')
            coordinate = (cell.get('row'), cell.get('column'))
            if (not all(isinstance(value, int) for value in coordinate)
                    or not 0 <= coordinate[0] < rows or not 0 <= coordinate[1] < columns
                    or coordinate in coordinates):
                raise ExportError('表格单元格坐标无效，备份未通过完整性检查')
            coordinates.add(coordinate)
            content = cell.get('content', [])
            if not isinstance(content, list):
                raise ExportError('表格单元格结构无效，备份未通过完整性检查')
            for node in content:
                _validate_cell_node(item, node, index)
        if rows * columns != len(coordinates):
            raise ExportError('表格单元格数量不完整，备份未通过完整性检查')
    for merge in structure.get('merge_info', []):
        if not isinstance(merge, dict):
            raise ExportError('表格合并区域无效，备份未通过完整性检查')
        try:
            row, column = int(merge['row']), int(merge['column'])
            row_span, column_span = int(merge.get('row_span', 1)), int(merge.get('column_span', 1))
        except (KeyError, TypeError, ValueError):
            raise ExportError('表格合并区域无效，备份未通过完整性检查') from None
        if row < 0 or column < 0 or row_span < 1 or column_span < 1 or row + row_span > rows or column + column_span > columns:
            raise ExportError('表格合并区域越界，备份未通过完整性检查')


def _validate_cell_node(table, node, index):
    if not isinstance(node, dict) or node.get('kind') not in {'text', 'code', 'media', 'sheet'}:
        raise ExportError('表格单元格包含不支持的节点，备份未通过完整性检查')
    if node['kind'] in {'text', 'code'}:
        if not isinstance(node.get('text'), str):
            raise ExportError('表格文字节点不完整，备份未通过完整性检查')
        return
    resource = index.get((table.get('role'), str(node.get('block_id'))))
    if resource is None or resource.get('kind') != node['kind']:
        raise ExportError('表格单元格引用的附件不存在，备份未通过完整性检查')


def _media_manifest(media_directory: Path) -> tuple[dict[str, str], int]:
    if media_directory.is_symlink() or media_directory.is_junction():
        raise ExportError('media directory is a link or reparse point')
    if not media_directory.exists():
        return {}, 0
    files, total = [], 0
    for path in media_directory.rglob("*"):
        parts = path.relative_to(media_directory).parts
        # Downloads and atomic archive writes are not frozen media yet.
        temporary_download = len(parts) > 1 and parts[0].startswith('download-')
        temporary_archive = len(parts) == 1 and parts[0].startswith('archive-')
        if temporary_download or temporary_archive:
            continue
        if path.is_symlink() or path.is_junction():
            raise ExportError('media contains a link or reparse point')
        if path.is_file():
            files.append(path)
            total += path.stat().st_size
            _check_capacity(len(files) + 2, total)
    return {path.relative_to(media_directory).as_posix(): _file_hash(path) for path in files}, total


def _file_hash(path: Path) -> str:
    with path.open("rb") as source:
        return _stream_hash(source)


def _stream_hash(source):
    digest = hashlib.sha256()
    for chunk in iter(lambda: source.read(64 * 1024), b''):
        digest.update(chunk)
    return digest.hexdigest()


def _check_capacity(entries: int, uncompressed_bytes: int) -> None:
    if entries > MAX_ARCHIVE_ENTRIES:
        raise ExportError(f'备份文件数量超过上限 {MAX_ARCHIVE_ENTRIES} 项（含数据库和清单）；请检查附件数量。')
    if uncompressed_bytes > MAX_EXTRACTED_BYTES:
        raise ExportError(f'备份解压后容量超过上限 {MAX_EXTRACTED_BYTES} 字节（含数据库、清单和附件）；请检查数据规模。')


def _check_manifest_size(size: int) -> None:
    if size > MAX_MANIFEST_BYTES:
        raise ExportError(f'备份清单超过大小上限 {MAX_MANIFEST_BYTES} 字节；请检查附件数量或文件名。')


def _safe_path(name):
    return safe_relative_path(name) and not PureWindowsPath(name).is_absolute()


def _reject_unsafe_paths(archive):
    entries = archive.infolist()
    _check_capacity(len(entries), sum(item.file_size for item in entries))
    if len({item.filename.casefold() for item in entries}) != len(entries):
        raise ExportError("archive contains duplicate paths")
    for item in entries:
        name = item.filename
        if stat.S_ISLNK(item.external_attr >> 16) or item.external_attr & 0x400:
            raise ExportError('archive contains a link or reparse point')
        if not _safe_path(name):
            raise ExportError("archive contains an unsafe or forbidden path")
