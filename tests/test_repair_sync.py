import json
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event, Timer
from types import SimpleNamespace

import pytest

from app.adapters.docx_reader import DocxReader
from app.adapters.lark_cli import LarkCliError
from app.learning.sync import publish_snapshot
from app.plugins.sources.candidates import CandidateError, approve_candidate
from app.plugins.sources.source_state import observe_missing_questions
from app.plugins.sources.source_sync import sync_registered_source
from app.storage.database import connect_database, initialize_database
from tests.helpers import add_source
from tests.test_docx_parser import heading, text_block
from tests.test_sync import blocks, draft


def live_theory(database):
    add_source(database, "live")
    database.execute("UPDATE source SET question_type='theory' WHERE id='live'")
    database.commit()


def run_live(database, monkeypatch, revision, content, client=None):
    monkeypatch.setattr(DocxReader, "read_latest", lambda *args: SimpleNamespace(
        revision=str(revision), blocks=content, page_count=1,
    ))
    return sync_registered_source(database, "live", client)


def test_transient_writer_lock_before_sync_run_recovers(tmp_path, monkeypatch, plugin_host):
    path = tmp_path / 'busy-sync.db'
    setup = connect_database(path)
    initialize_database(setup)
    add_source(setup, 'live')
    plugin_host(setup)
    setup.close()
    worker = connect_database(path)
    worker.execute('PRAGMA busy_timeout=50')
    blocker = connect_database(path)
    blocker.execute('BEGIN IMMEDIATE')
    release = Timer(0.15, blocker.rollback)
    monkeypatch.setattr(DocxReader, 'read_latest', lambda *args: SimpleNamespace(
        revision='1', blocks=[heading('q', 3, 'Why?'), text_block('r', 'A')], page_count=1,
    ))
    release.start()
    try:
        result = sync_registered_source(worker, 'live', SimpleNamespace())
        assert result['run_id']
        assert worker.execute('SELECT count(*) FROM sync_run WHERE source_id=?', ('live',)).fetchone()[0] == 1
        assert worker.execute('SELECT status FROM sync_run WHERE source_id=?', ('live',)).fetchone()[0] != 'failed'
    finally:
        release.join(timeout=2)
        blocker.close()
        worker.close()


def test_parallel_source_publications_wait_without_losing_a_document(tmp_path, monkeypatch, plugin_host):
    from app.plugins.sources import source_sync

    path = tmp_path / 'parallel-sync.db'
    setup = connect_database(path)
    initialize_database(setup)
    add_source(setup, 'first')
    add_source(setup, 'second')
    plugin_host(setup)
    setup.close()
    ready = Barrier(2)
    publishing = Event()
    original_publish = source_sync.publish_snapshot

    def read_latest(_reader, document_id):
        ready.wait(timeout=3)
        if document_id == 'document-second':
            assert publishing.wait(timeout=3)
        return SimpleNamespace(revision='1', blocks=[heading('q', 3, 'Why?'), text_block('r', 'A')], page_count=1)

    def slow_first(connection, source_id, *args, **kwargs):
        if source_id == 'first':
            publishing.set()
            time.sleep(0.25)
        return original_publish(connection, source_id, *args, **kwargs)

    def run(source_id):
        connection = connect_database(path)
        connection.execute('PRAGMA busy_timeout=50')
        try:
            return sync_registered_source(connection, source_id, SimpleNamespace())
        finally:
            connection.close()

    monkeypatch.setattr(DocxReader, 'read_latest', read_latest)
    monkeypatch.setattr(source_sync, 'publish_snapshot', slow_first)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(run, 'first')
        second = pool.submit(run, 'second')
        assert first.result(timeout=5)['run_id']
        assert second.result(timeout=5)['run_id']
    check = connect_database(path)
    try:
        assert check.execute("SELECT count(*) FROM sync_run WHERE status!='failed'").fetchone()[0] == 2
    finally:
        check.close()


@pytest.mark.parametrize("unrelated_changes", [False, True])
def test_source_content_round_trip(database, unrelated_changes):
    add_source(database)
    for index, answer in enumerate(["A", "B", "A"]):
        raw = blocks(str(index) if unrelated_changes else answer)
        publish_snapshot(database, "source-code", answer, answer, raw, [draft(reference=answer)], "v1")
    row = database.execute("SELECT v.reference_text FROM question q JOIN question_version v ON v.id=q.current_version_id").fetchone()
    assert row[0] == "A"
    assert database.execute("SELECT count(*) FROM question_version").fetchone()[0] == 2


def test_confirmed_theory_refreshes_without_reapproval(database, monkeypatch):
    live_theory(database)
    run_live(database, monkeypatch, 1, [heading("q", 3, "Why?"), text_block("r", "A")])
    candidate = database.execute("SELECT id FROM parser_candidate").fetchone()[0]
    question_id = approve_candidate(database, candidate)
    run_live(database, monkeypatch, 2, [heading("q", 3, "Why now?"), text_block("r", "B")])
    row = database.execute("SELECT v.prompt,v.reference_text FROM question q JOIN question_version v ON v.id=q.current_version_id WHERE q.id=?", (question_id,)).fetchone()
    assert tuple(row) == ("Why now?", "B")
    assert database.execute("SELECT count(*) FROM question").fetchone()[0] == 1
    assert approve_candidate(database, candidate) == question_id


def test_code_heading_demotion_excludes_confirmed_question(database, monkeypatch):
    add_source(database, "live")
    run_live(database, monkeypatch, 1, [heading("q", 3, "Explain loops"), text_block("r", "Use an invariant")])
    original = database.execute("SELECT current_version_id FROM question").fetchone()[0]

    result = run_live(database, monkeypatch, 2, [heading("q", 4, "Explain loops"), text_block("r", "Use an invariant")])

    row = database.execute("SELECT current_version_id,source_status FROM question").fetchone()
    assert tuple(row) == (original, "excluded_by_rule")
    assert result["excluded_by_heading_rule"] == 1

    run_live(database, monkeypatch, 3, [heading("q", 3, "Explain loops"), text_block("r", "Use an invariant")])
    assert database.execute("SELECT source_status FROM question").fetchone()[0] == "active"


def test_stale_candidate_cannot_overwrite_new_content(database, monkeypatch):
    live_theory(database)
    run_live(database, monkeypatch, 1, [heading("q", 3, "Why?"), text_block("r", "A")])
    old = database.execute("SELECT id FROM parser_candidate").fetchone()[0]
    run_live(database, monkeypatch, 2, [heading("q", 3, "Why?"), text_block("r", "B")])
    fresh = database.execute("SELECT id FROM parser_candidate WHERE status='pending'").fetchone()[0]
    approve_candidate(database, fresh)
    with pytest.raises(CandidateError):
        approve_candidate(database, old)
    assert database.execute("SELECT reference_text FROM question_version").fetchone()[0] == "B"


def test_rebuilt_anchor_requires_explicit_identity_decision(database, monkeypatch):
    live_theory(database)
    run_live(database, monkeypatch, 1, [heading("old", 3, "Why?"), text_block("r", "A")])
    question_id = approve_candidate(database, database.execute("SELECT id FROM parser_candidate").fetchone()[0])
    for revision in [2, 3]:
        run_live(database, monkeypatch, revision, [heading("new", 3, "Why?"), text_block("r", "A")])
    candidate = database.execute("SELECT id FROM parser_candidate WHERE status='pending'").fetchone()[0]
    with pytest.raises(CandidateError):
        approve_candidate(database, candidate)
    assert approve_candidate(database, candidate, existing_question_id=question_id) == question_id
    assert database.execute("SELECT count(*) FROM question").fetchone()[0] == 1
    assert database.execute("SELECT source_status FROM question").fetchone()[0] == "active"


def test_candidate_approval_replay_rejects_changed_identity_decision(database, monkeypatch):
    live_theory(database)
    run_live(database, monkeypatch, 1, [heading('old', 3, 'Why?'), text_block('r', 'A')])
    original = database.execute('SELECT id FROM parser_candidate').fetchone()[0]
    question_id = approve_candidate(database, original)
    run_live(database, monkeypatch, 2, [heading('new', 3, 'Why?'), text_block('r', 'A')])
    candidate = database.execute("SELECT id FROM parser_candidate WHERE status='pending'").fetchone()[0]

    assert approve_candidate(database, candidate, existing_question_id=question_id) == question_id
    assert approve_candidate(database, candidate, existing_question_id=question_id) == question_id
    assert database.execute("SELECT COUNT(*) FROM idempotency_record WHERE operation='candidate_approve'").fetchone()[0] == 2
    with pytest.raises(CandidateError, match='已按不同选择'):
        approve_candidate(database, candidate, as_new=True)
    assert database.execute('SELECT COUNT(*) FROM question').fetchone()[0] == 1


def test_new_candidate_approval_replay_keeps_its_original_choice(database, monkeypatch):
    live_theory(database)
    run_live(database, monkeypatch, 1, [heading('q', 3, 'Why?'), text_block('r', 'A')])
    candidate = database.execute('SELECT id FROM parser_candidate').fetchone()[0]
    question_id = approve_candidate(database, candidate, as_new=True)

    assert approve_candidate(database, candidate, as_new=True) == question_id
    with pytest.raises(CandidateError, match='已按不同选择'):
        approve_candidate(database, candidate)
    assert database.execute('SELECT COUNT(*) FROM question').fetchone()[0] == 1


def test_deleted_anchor_can_be_restored(database):
    add_source(database)
    publish_snapshot(database, "source-code", "1", "1", blocks(), [draft()], "v1")
    for _ in range(2):
        observe_missing_questions(database, "source-code", set(), True, False, True)
    observe_missing_questions(database, "source-code", {draft().main_anchor_block_id}, True, False, True)
    assert database.execute("SELECT active,missing_observation_count FROM source_binding").fetchone()[:] == (1, 0)
    assert database.execute("SELECT source_status FROM question").fetchone()[0] == "active"


def test_publish_failure_rolls_back_snapshot_and_question(database, monkeypatch):
    live_theory(database)
    def failure(*args):
        raise RuntimeError("injected candidate failure")
    monkeypatch.setattr("app.plugins.sources.source_sync._store_candidates", failure)
    with pytest.raises(RuntimeError):
        run_live(database, monkeypatch, 1, [heading("q", 3, "Why?"), text_block("r", "A")])
    assert database.execute("SELECT count(*) FROM source_snapshot").fetchone()[0] == 0
    assert database.execute("SELECT status FROM sync_run").fetchone()[0] == "failed"


def test_image_change_updates_basis_and_keeps_old_archive(database, monkeypatch):
    add_source(database, "live")
    raw = [heading("q", 3, "Move zero-图片"), {"block_id": "image", "block_type": 27,
           "image": {"token": "token"}}, text_block("r", "Use pointers")]
    class Images:
        content = b"\x89PNG\r\n\x1a\nfirst"
        def download_media(self, token, output, identity):
            output.write_bytes(self.content)
    client = Images()
    run_live(database, monkeypatch, 1, raw, client)
    client.content = b"\x89PNG\r\n\x1a\nchanged"
    run_live(database, monkeypatch, 1, raw, client)
    assert database.execute("SELECT count(DISTINCT review_basis_id) FROM question_version").fetchone()[0] == 2
    rows = database.execute("SELECT materials_json FROM version_resources").fetchall()
    assert len({json.loads(row[0])[0]["sha256"] for row in rows}) == 2


def test_failed_image_is_not_assignable(database, monkeypatch):
    from datetime import date

    from app.plugins.today.tasks import create_daily_plan
    add_source(database, "live")
    raw = [heading("q", 3, "Move zero-图片"), {"block_id": "image", "block_type": 27,
           "image": {"token": "token"}}, text_block("r", "Use pointers")]
    def fail(*args):
        raise LarkCliError("permission denied")
    run_live(database, monkeypatch, 1, raw, SimpleNamespace(download_media=fail))
    plan = create_daily_plan(database, date(2026, 9, 1), 1, 0, {}, "plan")
    assert plan["tasks"] == []
    assert plan["shortages"]["code"] == 1


def test_old_image_binding_cannot_override_new_ambiguous_roles(database, monkeypatch):
    add_source(database, 'live')
    client = SimpleNamespace(download_media=lambda token, output, identity:
                             output.write_bytes(b'\x89PNG\r\n\x1a\nfixture'))
    marked = [heading('q', 3, 'Move zero-图片'),
              {'block_id': 'image', 'block_type': 27, 'image': {'token': 'token'}},
              text_block('answer', 'Use pointers')]
    run_live(database, monkeypatch, 1, marked, client)
    original = database.execute('SELECT current_version_id FROM question').fetchone()[0]

    run_live(database, monkeypatch, 2, [heading('q', 3, 'Move zero'), *marked[1:]], client)

    assert database.execute('SELECT current_version_id FROM question').fetchone()[0] == original
    assert database.execute('SELECT source_status FROM question').fetchone()[0] == 'missing_pending'
    assert database.execute("SELECT COUNT(*) FROM parser_candidate WHERE status='pending'").fetchone()[0] == 1
