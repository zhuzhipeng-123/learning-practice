import sqlite3
from pathlib import Path

from app.core.exports import export_learning_data, verify_export
from app.storage.database import connect_database


def test_export_and_restore_include_database_and_media(
    database: sqlite3.Connection,
    tmp_path: Path,
) -> None:
    database.execute(
        "INSERT INTO question(id, question_type, source_kind, created_at) "
        "VALUES ('q1', 'code', 'derived', '2026-09-11T00:00:00Z')"
    )
    database.commit()
    media = tmp_path / "media"
    media.mkdir()
    (media / "example.png").write_bytes(b"safe-media")
    transient = media / "download-in-progress"
    transient.mkdir()
    (transient / "image.bin").write_bytes(b"partial-download")
    (media / "archive-in-progress.png").write_bytes(b"partial-archive")
    archive = tmp_path / "export.zip"

    export_learning_data(database, archive, media)
    result = verify_export(archive, tmp_path / "restore")

    assert result == {"question_count": 1, "media_count": 1, "asset_count": 0}


def test_export_during_uncommitted_write_keeps_a_consistent_snapshot(database, tmp_path):
    database.execute(
        "INSERT INTO question(id, question_type, source_kind, created_at) "
        "VALUES ('committed', 'code', 'derived', '2026-09-11T00:00:00Z')"
    )
    database.commit()
    database_path = Path(database.execute('PRAGMA database_list').fetchone()[2])
    writer = connect_database(database_path)
    try:
        writer.execute(
            "INSERT INTO question(id, question_type, source_kind, created_at) "
            "VALUES ('in-progress', 'code', 'derived', '2026-09-11T00:00:00Z')"
        )
        archive = export_learning_data(database, tmp_path / 'during-write.zip', tmp_path / 'media')
        assert verify_export(archive, tmp_path / 'restore')['question_count'] == 1
        writer.commit()
        assert database.execute('SELECT COUNT(*) FROM question').fetchone()[0] == 2
    finally:
        writer.close()
