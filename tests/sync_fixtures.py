"""Shared synthetic test fixtures; no test-module imports."""

from types import SimpleNamespace

from app.adapters.docx_reader import DocxReader
from app.learning.sync import publish_snapshot
from app.learning.theory_scope import theory_catalog
from app.parsers.docx import parse_docx_blocks
from app.plugins.sources.source_sync import sync_registered_source
from tests.helpers import add_source
from tests.service_fixtures import TableMedia
from tests.source_fixtures import heading, text_block


def full_sync(database, monkeypatch, blocks, client=None, revision='synthetic-1'):
    if not database.execute("SELECT 1 FROM source WHERE id='table-source'").fetchone():
        add_source(database, 'table-source')
        database.execute("UPDATE source SET question_type='theory' WHERE id='table-source'")
        database.commit()
    monkeypatch.setattr(DocxReader, 'read_latest', lambda *args: SimpleNamespace(
        revision=revision, blocks=blocks, page_count=1))
    return sync_registered_source(database, 'table-source', client or TableMedia())


def publish_tree(database, source_id, revision='1', root='同名模块', include_b=True, moved=False):
    if not database.execute('SELECT 1 FROM source WHERE id=?', (source_id,)).fetchone():
        add_source(database, source_id)
        database.execute("UPDATE source SET question_type='theory' WHERE id=?", (source_id,))
    blocks = [heading('root', 1, root)]
    if moved:
        blocks += [heading('parent', 1, '新父级')]
    blocks += [heading('a', 2, '子模块 A'), heading('qa', 3, '问题 A'), text_block('aa', '回答 A')]
    if include_b:
        blocks += [heading('b', 2, '子模块 B'), heading('qb', 3, '问题 B'), text_block('ab', '回答 B')]
    parsed = parse_docx_blocks(source_id, 'document-' + source_id, 'theory', blocks)
    publish_snapshot(database, source_id, revision, revision, blocks, parsed.published, 'scope-test')
    return theory_catalog(database)


def live_theory(database):
    add_source(database, "live")
    database.execute("UPDATE source SET question_type='theory' WHERE id='live'")
    database.commit()


def run_live(database, monkeypatch, revision, content, client=None):
    monkeypatch.setattr(DocxReader, "read_latest", lambda *args: SimpleNamespace(
        revision=str(revision), blocks=content, page_count=1,
    ))
    return sync_registered_source(database, "live", client)
