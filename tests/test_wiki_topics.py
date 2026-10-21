"""Wiki structure, version receipts, protected evidence, and complete recovery."""
import json
import sqlite3
from contextlib import closing

import pytest

from app.core.idempotency import IdempotencyConflictError
from app.core.ownership import ownership_snapshots
from app.plugins.wiki.services.topics import (
    create_topic,
    get_topic,
    link_question,
    read_topics,
    save_revision,
    set_relation,
    update_topic,
)
from app.storage.database import connect_database, initialize_database
from app.storage.migrations import CURRENT_VERSION
from app.storage.ownership_schema import WIKI_TABLES
from tests.test_theory_scope import publish_tree


def change(db, topic, key, **changes):
    value = {**get_topic(db, topic['id']), **changes}
    return update_topic(db, topic['id'], value['title'], value['parent_id'], value['sort_order'],
                        bool(value['archived']), topic['version'], key)


def related(db, first, second, key, *, kind='related', active=True):
    return set_relation(db, first['id'], second['id'], kind, get_topic(db, first['id'])['version'],
                        get_topic(db, second['id'])['version'], key, active=active)


def questions(db):
    publish_tree(db, 'wiki-source')
    return [dict(row) for row in db.execute('SELECT id,current_version_id FROM question ORDER BY id')]


def test_migration_does_not_seed_topics_or_alter_existing_facts(tmp_path, monkeypatch):
    with closing(connect_database(tmp_path/'old.db')) as db:
        with monkeypatch.context() as previous:
            previous.setattr('app.storage.migrations.CURRENT_VERSION',23)
            initialize_database(db)
        publish_tree(db, 'old-source')
        db.commit()
        tables = [row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
                  if row[0] not in {'schema_version','plugin_registry'}]
        before = {table:[tuple(row) for row in db.execute(f'SELECT * FROM {table}')] for table in tables}
        initialize_database(db)
        assert db.execute('SELECT MAX(version) FROM schema_version').fetchone()[0] == CURRENT_VERSION
        assert len(list(tmp_path.glob('pre-migration-v23-*.db'))) == 1
        assert db.execute('PRAGMA foreign_key_check').fetchall() == []
        assert db.execute('SELECT count(*) FROM wiki_topic').fetchone()[0] == 0
        assert set(ownership_snapshots(db)['wiki']['owns_tables']) == WIKI_TABLES
        for table, rows in before.items():
            assert [tuple(row) for row in db.execute(f'SELECT * FROM {table}')] == rows, table


def test_stable_identity_single_parent_and_independent_cycle_guards(database):
    first = create_topic(database, 'Same title', 'root')
    second = create_topic(database, 'Same title', 'child', parent_id=first['id'])
    third = create_topic(database, 'Third', 'grandchild', parent_id=second['id'])
    assert first['id'] != second['id']
    before = list(database.iterdump())
    with pytest.raises(ValueError, match='成环'):
        change(database, first, 'cycle', parent_id=third['id'])
    assert list(database.iterdump()) == before
    with pytest.raises(sqlite3.IntegrityError, match='cycle'):
        database.execute('UPDATE wiki_topic SET parent_id=? WHERE id=?', (third['id'],first['id']))
    database.rollback()
    moved = change(database, third, 'move', parent_id=first['id'])
    assert moved['id'] == third['id'] and moved['parent_id'] == first['id']
    related(database, first, second, 'related-even-when-parent')
    related(database, first, third, 'pre-one', kind='prerequisite')
    related(database, third, second, 'pre-two', kind='prerequisite')
    with pytest.raises(ValueError, match='成环'):
        related(database, second, first, 'pre-cycle', kind='prerequisite')
    assert database.execute("SELECT count(*) FROM wiki_topic_relation WHERE kind='prerequisite'").fetchone()[0] == 2


def test_receipt_precedes_stale_version_and_changed_payload_conflicts(database):
    first = create_topic(database, 'Original', 'create')
    renamed = change(database, first, 'rename', title='Second')
    newest = change(database, renamed, 'rename-again', title='Third')
    assert create_topic(database, 'Original', 'create') == first
    assert change(database, first, 'rename', title='Second') == renamed
    assert get_topic(database, first['id']) == newest
    with pytest.raises(IdempotencyConflictError):
        change(database, first, 'rename', title='Changed old payload')
    with pytest.raises(IdempotencyConflictError):
        change(database, first, 'stale-new-key', title='Old tab')


def test_related_normalization_and_two_endpoint_versions(database):
    first = create_topic(database, 'A', 'a')
    second = create_topic(database, 'B', 'b')
    related(database, first, second, 'rel')
    assert get_topic(database, first['id'])['version'] == first['version'] + 1
    assert get_topic(database, second['id'])['version'] == second['version'] + 1
    related(database, second, first, 'reverse')
    assert database.execute('SELECT count(*) FROM wiki_topic_relation').fetchone()[0] == 1
    row = database.execute('SELECT * FROM wiki_topic_relation').fetchone()
    assert row['from_topic_id'] < row['to_topic_id']
    before = list(database.iterdump())
    with pytest.raises(IdempotencyConflictError):
        set_relation(database, first['id'],second['id'],'prerequisite',first['version'],second['version'],'stale-edge')
    assert list(database.iterdump()) == before
    related(database, first, second, 'remove', active=False)
    assert database.execute('SELECT count(*) FROM wiki_topic_relation').fetchone()[0] == 0


def test_many_to_many_links_and_archive_preserve_learning_identity(database):
    pool = questions(database)
    facts = {table:[tuple(row) for row in database.execute(f'SELECT * FROM {table}')]
             for table in ('question','question_version','source','review_basis','task','attempt','evaluation','valid_review_pass')}
    first = create_topic(database, 'A', 'a')
    second = create_topic(database, 'B', 'b')
    first = link_question(database,first['id'],pool[0]['id'],first['version'],'link-a')
    second = link_question(database,second['id'],pool[0]['id'],second['version'],'link-b')
    duplicate = link_question(database,first['id'],pool[0]['id'],first['version'],'link-again')
    assert duplicate['version'] == first['version']
    archived = change(database, first, 'archive', archived=True)
    assert archived['archived'] == 1
    assert [row['id'] for row in read_topics(database)] == [second['id']]
    assert len(read_topics(database, include_archived=True)) == 2
    assert database.execute('SELECT count(*) FROM wiki_topic_question').fetchone()[0] == 2
    assert database.execute('SELECT count(*) FROM wiki_topic_revision').fetchone()[0] == 2
    for table, rows in facts.items():
        assert [tuple(row) for row in database.execute(f'SELECT * FROM {table}')] == rows, table


def test_revision_citations_freeze_versions_and_expose_exact_direct_union(database):
    pool = questions(database)
    topic = create_topic(database, 'Main', 'main')
    child = create_topic(database, 'Child', 'child', parent_id=topic['id'])
    topic = link_question(database,topic['id'],pool[0]['id'],topic['version'],'link-main')
    link_question(database,child['id'],pool[1]['id'],child['version'],'link-child')
    citation = {'kind':'question_version','target':pool[0]['current_version_id'],'label':'Frozen reference'}
    source = {'kind':'source','target':'wiki-source','label':'Original source'}
    url = {'kind':'url','target':'https://example.org/guide','label':'HTTPS source'}
    first = save_revision(database,topic['id'],'Private explanation',[citation,source,url],
                           topic['version'],topic['current_revision_id'],'save')
    exposures = [tuple(row) for row in database.execute('SELECT * FROM question_exposure')]
    assert [row[0] for row in exposures] == [pool[0]['id']]
    assert 'body_text' not in first and 'Private explanation' not in json.dumps(read_topics(database))
    assert save_revision(database,topic['id'],'Private explanation',[citation,source,url],
                         topic['version'],topic['current_revision_id'],'save') == first
    assert [tuple(row) for row in database.execute('SELECT * FROM question_exposure')] == exposures
    old_revision = first['current_revision_id']
    second = save_revision(database,topic['id'],'New note',[],first['version'],old_revision,'save-new')
    assert second['current_revision_id'] != old_revision
    assert database.execute('SELECT body_text FROM wiki_topic_revision WHERE id=?',(old_revision,)).fetchone()[0] == 'Private explanation'
    assert database.execute('SELECT question_version_id FROM wiki_topic_citation WHERE revision_id=? AND position=0',
                            (old_revision,)).fetchone()[0] == pool[0]['current_version_id']
    assert save_revision(database,topic['id'],'Private explanation',[citation,source,url],
                         topic['version'],topic['current_revision_id'],'save') == first
    assert get_topic(database,topic['id']) == second


def test_citation_only_question_is_exposed_without_neighbor_propagation(database):
    pool = questions(database)
    topic = create_topic(database,'Topic','topic')
    neighbor = create_topic(database,'Neighbor','neighbor')
    link_question(database,neighbor['id'],pool[0]['id'],neighbor['version'],'neighbor-link')
    related(database,topic,neighbor,'related')
    topic = get_topic(database,topic['id'])
    save_revision(database,topic['id'],'Explanation',[{'kind':'question_version','target':pool[1]['current_version_id'],'label':'quote'}],
                   topic['version'],topic['current_revision_id'],'save')
    assert [row[0] for row in database.execute('SELECT question_id FROM question_exposure')] == [pool[1]['id']]
    assert database.execute('SELECT count(*) FROM valid_review_pass').fetchone()[0] == 0


@pytest.mark.parametrize('citation', [
    {'kind':'url','target':'https://user:password@example.org/a','label':'Unsafe'},
    {'kind':'url','target':'https://example.org:0/a','label':'Unsafe'},
    {'kind':'url','target':'https://example.org/\u2003a','label':'Unsafe'},
    {'kind':'url','target':'javascript:alert(1)','label':'Unsafe'},
    {'kind':'question_version','target':'missing','label':'Unknown'},
    {'kind':'source','target':'missing','label':'Unknown'},
    {'kind':'other','target':'unknown','label':'Unknown'},
    {'kind':[],'target':'https://example.org','label':'Invalid type'},
    {'kind':{},'target':'https://example.org','label':'Invalid type'},
    {'kind':'url','target':'https://example.org','label':'ok','extra':'not allowed'},
])
def test_bad_citation_rolls_back_all_revision_and_exposure_writes(database, citation):
    topic = create_topic(database,'Topic','topic')
    before = list(database.iterdump())
    with pytest.raises(ValueError):
        save_revision(database,topic['id'],'New body',[citation],topic['version'],topic['current_revision_id'],'invalid')
    assert list(database.iterdump()) == before


def test_cross_topic_revision_pointer_and_immutable_records(database):
    first = create_topic(database,'First','first')
    second = create_topic(database,'Second','second')
    for statement, args in [
        ('UPDATE wiki_topic SET current_revision_id=? WHERE id=?',(second['current_revision_id'],first['id'])),
        ('UPDATE wiki_topic_revision SET body_text=? WHERE id=?',('modified',first['current_revision_id'])),
        ('DELETE FROM wiki_topic_revision WHERE id=?',(first['current_revision_id'],)),
        ('UPDATE wiki_topic_event SET details_json=?',('{}',)),
    ]:
        with pytest.raises(sqlite3.IntegrityError):
            database.execute(statement,args)
        database.rollback()
    before = list(database.iterdump())
    with pytest.raises(IdempotencyConflictError):
        save_revision(database,first['id'],'body',[],first['version'],second['current_revision_id'],'mismatch')
    assert list(database.iterdump()) == before


def test_sealed_revision_citations_cannot_be_appended_or_rewritten(database):
    topic = create_topic(database,'Frozen topic','topic')
    topic = save_revision(database,topic['id'],'Original note',
                           [{'kind':'url','target':'https://example.org/original','label':'Original'}],
                           topic['version'],topic['current_revision_id'],'save')
    revision = topic['current_revision_id']
    statements = [
        ("INSERT INTO wiki_topic_citation VALUES (?,1,'url',NULL,NULL,'https://example.org/added','Added')", (revision,)),
        ("UPDATE wiki_topic_citation SET url='https://example.org/replaced' WHERE revision_id=?", (revision,)),
        ('DELETE FROM wiki_topic_citation WHERE revision_id=?', (revision,)),
        ('UPDATE wiki_topic_revision SET sealed=0 WHERE id=?', (revision,)),
    ]
    before = list(database.iterdump())
    for sql, args in statements:
        with pytest.raises(sqlite3.IntegrityError):
            database.execute(sql,args)
        database.rollback()
        assert list(database.iterdump()) == before
    database.execute("INSERT INTO wiki_topic_revision VALUES('unfinished',?,'draft','manual','2026-10-19',0)", (topic['id'],))
    with pytest.raises(sqlite3.IntegrityError, match='mismatch'):
        database.execute("UPDATE wiki_topic SET current_revision_id='unfinished' WHERE id=?", (topic['id'],))
    database.rollback()


def test_save_large_topic_uses_bounded_events_and_full_exposure_set(database):
    topic = create_topic(database,'Large topic','topic')
    ids = ['question_' + str(number).zfill(32) for number in range(5000)]
    database.executemany("INSERT INTO question(id,question_type,source_kind,created_at) VALUES (?,'theory','feishu','2026-10-19')",
                         [(question_id,) for question_id in ids])
    database.executemany("INSERT INTO wiki_topic_question VALUES (?,?,'manual','',1,'2026-10-19','2026-10-19')",
                         [(topic['id'],question_id) for question_id in ids])
    database.commit()
    saved = save_revision(database,topic['id'],'Short note',[],topic['version'],topic['current_revision_id'],'save-large')
    assert saved['has_body']
    assert database.execute('SELECT count(*) FROM question_exposure').fetchone()[0] == 5000
    details = json.loads(database.execute("SELECT details_json FROM wiki_topic_event WHERE action='revision'").fetchone()[0])
    assert details['exposed_question_count'] == 5000 and len(details['exposed_question_hash']) == 64
    assert len(json.dumps(details)) < 1000


def test_sqlite_replace_cannot_rebind_topic_revision_or_event(database):
    first = create_topic(database,'Root','root')
    child = create_topic(database,'Child','child',parent_id=first['id'])
    event = database.execute('SELECT id,created_at FROM wiki_topic_event LIMIT 1').fetchone()
    revision = database.execute('SELECT created_at FROM wiki_topic_revision WHERE id=?',
                                 (first['current_revision_id'],)).fetchone()
    assert database.execute('PRAGMA recursive_triggers').fetchone()[0] == 0
    statements = [
        ("INSERT OR REPLACE INTO wiki_topic_revision VALUES (?,?,'Changed body','manual',?,1)",
         (first['current_revision_id'],first['id'],revision[0])),
        ("INSERT OR REPLACE INTO wiki_topic_event VALUES (?,?,'rewritten','{}',?)",
         (event['id'],first['id'],event['created_at'])),
        ("INSERT OR REPLACE INTO wiki_topic VALUES (?,?,'Rebound root',0,0,1,?)",
         (first['id'],child['id'],first['current_revision_id'])),
    ]
    before = list(database.iterdump())
    for sql, args in statements:
        with pytest.raises(sqlite3.IntegrityError,match='replaced'):
            database.execute(sql,args)
        database.rollback()
        assert list(database.iterdump()) == before


@pytest.mark.parametrize('same_key', [False, True])
def test_real_connections_serialize_frozen_requests_and_observed_versions(database, same_key):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    topic = create_topic(database,'Original','topic')
    path = database.execute('PRAGMA database_list').fetchone()[2]
    barrier = Barrier(2)
    def write(index):
        with closing(connect_database(path)) as db:
            barrier.wait(timeout=5)
            try:
                return change(db,topic,'same' if same_key else f'writer-{index}',
                               title='Same' if same_key else f'Choice {index}')
            except IdempotencyConflictError:
                return 'conflict'
    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(write,range(2)))
    if same_key:
        assert results[0] == results[1]
    else:
        assert sum(result == 'conflict' for result in results) == 1
    assert get_topic(database,topic['id'])['version'] == 2
    assert database.execute("SELECT count(*) FROM wiki_topic_event WHERE action='update'").fetchone()[0] == 1


def test_read_projections_are_query_only_and_do_not_contain_body(database):
    topic = create_topic(database,'First','first')
    save_revision(database,topic['id'],'SECRET EXPLANATION',[],topic['version'],topic['current_revision_id'],'body')
    before = list(database.iterdump())
    database.execute('PRAGMA query_only=ON')
    assert 'SECRET' not in json.dumps(read_topics(database))
    assert get_topic(database,topic['id'])['has_body'] == 1
    assert list(database.iterdump()) == before
    database.execute('PRAGMA query_only=OFF')


def test_missing_wiki_runtime_rejects_new_writes_but_retains_saved_receipts(database):
    from app.core.plugin_runtime import (
        PluginUnavailable,
        bind_runtime,
        release_runtime,
        runtime_for,
    )
    registry = runtime_for(database)
    topic = create_topic(database,'Saved','saved')
    release_runtime(database)
    try:
        assert create_topic(database,'Saved','saved') == topic
        with pytest.raises(PluginUnavailable):
            create_topic(database,'New','new')
        assert len(read_topics(database)) == 1
    finally:
        bind_runtime(database,registry)


def test_all_wiki_tables_survive_disabled_code_free_backup_and_fresh_restore(database,tmp_path,monkeypatch):
    from app.core.exports import export_learning_data, verify_export
    from scripts.restore_backup import restore_backup
    pool = questions(database)
    topic = create_topic(database,'Saved topic','saved')
    other = create_topic(database,'Neighbor','other')
    related(database,topic,other,'relation')
    topic = get_topic(database,topic['id'])
    topic = link_question(database,topic['id'],pool[0]['id'],topic['version'],'link')
    save_revision(database,topic['id'],'Retained note',[{'kind':'source','target':'wiki-source','label':'source'}],
                  topic['version'],topic['current_revision_id'],'revision')
    database.execute("UPDATE plugin_registry SET desired_enabled=0 WHERE plugin_id='wiki'")
    database.commit()
    expected = {table:[tuple(row) for row in database.execute(f'SELECT * FROM {table} ORDER BY rowid')]
                for table in WIKI_TABLES}
    monkeypatch.setattr('app.core.plugin_registry.importlib.import_module',lambda *_: pytest.fail('backup imports plugin'))
    archive = export_learning_data(database,tmp_path/'full.zip',tmp_path/'media')
    assert verify_export(archive,tmp_path/'verification')['question_count'] == len(pool)
    restore_backup(archive,tmp_path/'new-restore')
    with closing(connect_database(tmp_path/'new-restore'/'learning.db')) as db:
        for table, rows in expected.items():
            assert [tuple(row) for row in db.execute(f'SELECT * FROM {table} ORDER BY rowid')] == rows
        assert db.execute('PRAGMA foreign_key_check').fetchall() == []
