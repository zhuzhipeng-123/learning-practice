"""Verify a backup and recover it into a new, isolated data directory."""

import argparse
import json
import shutil
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory

from app.config import learning_data_directory
from app.services.exports import ExportError, verify_export


def restore_backup(archive_path: Path, destination: Path) -> dict[str, int]:
    archive_path = archive_path.resolve()
    destination = destination.resolve()
    active = learning_data_directory().resolve()
    if destination == active or destination.is_relative_to(active) or active.is_relative_to(destination):
        raise ExportError('recovery destination must be outside the active learning data directory')
    if destination.exists():
        raise ExportError('recovery destination already exists; choose a new directory')
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination.parent, prefix='restore-') as temporary:
        stage = Path(temporary)
        frozen = stage / 'backup.zip'
        shutil.copyfile(archive_path, frozen)
        counts = verify_export(frozen, stage / 'verification')
        recovered = stage / 'data'
        recovered.mkdir()
        # Verification checks the complete member list, paths, sizes and hashes.
        # Extract the same private copy, not an archive that can change afterward.
        with zipfile.ZipFile(frozen) as archive:
            for name in archive.namelist():
                if name != 'manifest.json':
                    archive.extract(name, recovered)
        (recovered / 'media').mkdir(exist_ok=True)
        # Reserve without replacement even if another process creates the destination.
        destination.mkdir()
        try:
            for child in recovered.iterdir():
                shutil.move(str(child), str(destination / child.name))
        except BaseException:
            # Only this invocation owns the new destination and its copied files.
            shutil.rmtree(destination)
            raise
    return counts


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path)
    parser.add_argument('--destination', required=True, type=Path)
    args = parser.parse_args()
    try:
        result = restore_backup(args.archive, args.destination)
    except (ExportError, OSError, zipfile.BadZipFile) as error:
        parser.exit(1, f'Recovery failed: {error}\n')
    print(json.dumps({'destination': str(args.destination.resolve()), **result}, ensure_ascii=False))


if __name__ == '__main__':
    main()
