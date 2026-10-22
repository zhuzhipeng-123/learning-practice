import sqlite3
from contextlib import closing
from datetime import UTC, date, datetime
from types import SimpleNamespace

import pytest

from app.adapters.docx_reader import DocxReader
from app.learning.practice import add_question_to_review
from app.learning.review import record_valid_pass
from app.plugins.sources.source_sync import sync_registered_source
from app.plugins.today.tasks import create_daily_plan
from app.storage.database import connect_database
from app.storage.migrations import MIGRATION_17, migrate
from tests.helpers import add_source, remove_migrations_after
from tests.test_docx_parser import heading, text_block
from tests.test_practice_review import seed_question
from tests.test_structured_materials import (
    BrokenTableMedia,
    TableMedia,
    TableSheet,
    native_table_blocks,
)


class TableResources(TableMedia, TableSheet):
    pass


def make_v16_dependency_table(database):
    remove_migrations_after(database, 16)
    database.execute('DROP TABLE source_dependency')
    database.execute("CREATE TABLE source_dependency (id TEXT PRIMARY KEY, "
                     "source_id TEXT NOT NULL REFERENCES source(id), "
                     "kind TEXT NOT NULL CHECK(kind IN ('media','sheet')), "
                     "token TEXT NOT NULL, subresource_id TEXT, revision TEXT, "
                     "content_hash TEXT, status TEXT NOT NULL DEFAULT 'pending', "
                     "last_error TEXT, UNIQUE(source_id,kind,token,subresource_id))")
    database.execute('DELETE FROM schema_version WHERE version>=17')
    database.commit()


def one_cell_table_blocks():
    return [heading('module', 1, 'Matrix'), heading('question', 3, 'Read the cell'),
            {'block_id': 'small-table', 'block_type': 31, 'children': ['cell'],
             'table': {'property': {'row_size': 1, 'column_size': 1}}},
            {'block_id': 'cell', 'block_type': 32, 'children': ['value']},
            text_block('value', 'Synthetic value')]


def full_sync(database, monkeypatch, blocks, client=None, revision='synthetic-1'):
    if not database.execute("SELECT 1 FROM source WHERE id='table-source'").fetchone():
        add_source(database, 'table-source')
        database.execute("UPDATE source SET question_type='theory' WHERE id='table-source'")
        database.commit()
    monkeypatch.setattr(DocxReader, 'read_latest', lambda *args: SimpleNamespace(
        revision=revision, blocks=blocks, page_count=1))
    return sync_registered_source(database, 'table-source', client or TableMedia())


def test_native_table_reaches_database_through_complete_source_sync(database, monkeypatch):
    result = full_sync(database, monkeypatch, native_table_blocks())

    assert result['partial'] is False
    assert database.execute("SELECT COUNT(*) FROM source_dependency WHERE source_id=? AND kind='table'",
                            ('table-source',)).fetchone()[0] == 1
    assert database.execute("SELECT COUNT(*) FROM question_version WHERE material_status='complete'").fetchone()[0] == 1
    assert database.execute('PRAGMA foreign_key_check').fetchall() == []
    assert full_sync(database, monkeypatch, native_table_blocks())['partial'] is False
    assert database.execute("SELECT COUNT(*) FROM question_version").fetchone()[0] == 1


def test_mixed_questions_and_nested_table_resources_sync(database, monkeypatch):
    blocks = native_table_blocks() + [heading('q2', 3, 'What does the plain note say?'),
                                      text_block('answer2', 'It says forty two.')]
    blocks[9]['children'].append('nested-sheet')
    blocks.append({'block_id': 'nested-sheet', 'block_type': 30,
                   'sheet': {'token': 'book_sheet'}})
    result = full_sync(database, monkeypatch, blocks, TableResources())
    assert result['partial'] is False
    assert {row[0] for row in database.execute(
        "SELECT kind FROM source_dependency WHERE source_id='table-source' AND status='complete'"
    )} == {'table', 'media', 'sheet'}
    assert database.execute("SELECT COUNT(*) FROM question_version WHERE material_status='complete'").fetchone()[0] == 2


def test_missing_nested_attachment_does_not_publish_complete_table(database, monkeypatch):
    result = full_sync(database, monkeypatch, native_table_blocks(), BrokenTableMedia())
    assert result['partial'] is True
    assert database.execute("SELECT status FROM source_dependency WHERE kind='table'").fetchone()[0] != 'complete'
    assert database.execute("SELECT material_status FROM question_version").fetchone()[0] != 'complete'


def test_v16_table_sync_failure_recovers_after_migration(database, monkeypatch, tmp_path):
    make_v16_dependency_table(database)
    with pytest.raises(sqlite3.IntegrityError, match='CHECK constraint'):
        full_sync(database, monkeypatch, one_cell_table_blocks())
    assert database.execute("SELECT COUNT(*) FROM question_version").fetchone()[0] == 0
    assert database.execute("SELECT status FROM sync_run").fetchone()[0] == 'failed'

    migrate(database)
    assert len(list(tmp_path.glob('pre-migration-v16-*.db'))) == 1
    assert full_sync(database, monkeypatch, one_cell_table_blocks())['partial'] is False
    assert database.execute("SELECT kind,status FROM source_dependency WHERE kind='table'").fetchone()[:] == (
        'table', 'complete')
    assert database.execute('PRAGMA foreign_key_check').fetchall() == []


def test_v16_migration_preserves_dependencies_and_question_history(database, tmp_path):
    question_id = seed_question(database, 'theory')
    now = datetime(2026, 9, 1, tzinfo=UTC)
    round_id = add_question_to_review(database, question_id, 'explicit_click', now)
    plan = create_daily_plan(database, date(2026, 9, 1), 0, 1, {}, 'migration-plan', 1)
    task = plan['tasks'][0]
    database.execute("INSERT INTO attempt(id,task_id,question_version_id,review_round_id,entry_mode,"
                     "started_at,submitted_at,activity_date,answer_text) "
                     "VALUES ('legacy-attempt',?,?,?,'review',?,?,'2026-09-01','saved answer')",
                     (task['id'], task['question_version_id'], round_id,
                      now.isoformat(), now.isoformat()))
    record_valid_pass(database, 'legacy-attempt', True)
    make_v16_dependency_table(database)
    for kind in ('media', 'sheet'):
        database.execute("INSERT INTO source_dependency VALUES (?,?,?,?,?,?,?,?,?)",
                         (f'old-{kind}', 'source-theory', kind, f'token-{kind}', f'block-{kind}',
                          'old-revision', f'hash-{kind}', 'complete', None))
    database.commit()

    migrate(database)

    from app.storage.migrations import CURRENT_VERSION
    assert database.execute('SELECT MAX(version) FROM schema_version').fetchone()[0] == CURRENT_VERSION
    assert [tuple(row) for row in database.execute(
        'SELECT id,kind,revision,content_hash,status FROM source_dependency ORDER BY kind'
    )] == [('old-media', 'media', 'old-revision', 'hash-media', 'complete'),
          ('old-sheet', 'sheet', 'old-revision', 'hash-sheet', 'complete')]
    assert database.execute('SELECT COUNT(*) FROM question_version WHERE question_id=?',
                            (question_id,)).fetchone()[0] == 1
    assert database.execute("SELECT answer_text FROM attempt WHERE id='legacy-attempt'").fetchone()[0] == 'saved answer'
    assert database.execute('SELECT COUNT(*) FROM valid_review_pass WHERE review_round_id=?',
                            (round_id,)).fetchone()[0] == 1
    backup = next(tmp_path.glob('pre-migration-v16-*.db'))
    with closing(connect_database(backup)) as old:
        assert old.execute('SELECT MAX(version) FROM schema_version').fetchone()[0] == 16
        assert old.execute('SELECT COUNT(*) FROM source_dependency').fetchone()[0] == 2
    assert database.execute('PRAGMA foreign_key_check').fetchall() == []


def test_v16_migration_failure_rolls_back_and_keeps_backup(database, tmp_path, monkeypatch):
    add_source(database, 'legacy-source')
    make_v16_dependency_table(database)
    database.execute("INSERT INTO source_dependency VALUES "
                     "('old','legacy-source','media','token','block',NULL,'hash','complete',NULL)")
    database.commit()
    monkeypatch.setattr('app.storage.migrations.MIGRATION_17',
                        [*MIGRATION_17, 'INSERT INTO missing_migration_table VALUES (1)'])

    with pytest.raises(sqlite3.OperationalError, match='missing_migration_table'):
        migrate(database)

    assert database.execute('SELECT MAX(version) FROM schema_version').fetchone()[0] == 16
    assert database.execute("SELECT id,kind FROM source_dependency").fetchone()[:] == ('old', 'media')
    assert not database.execute("SELECT 1 FROM sqlite_master WHERE name='source_dependency_next'").fetchone()
    assert len(list(tmp_path.glob('pre-migration-v16-*.db'))) == 1
    assert database.execute('PRAGMA foreign_key_check').fetchall() == []
