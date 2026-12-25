"""Non-blocking, per-source refresh; network work owns a separate connection."""

import json
import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from functools import partial
from threading import Lock

from app.core.idempotency import IdempotencyConflictError, _payload_hash
from app.core.model_batches import prepare_batches, prepare_format_retry
from app.core.model_jobs import ModelJobError
from app.core.model_json import parse_model_json
from app.core.plugin_runtime import PluginUnavailable, require_plugin, runtime_token
from app.core.plugin_runtime import execute_model as run_module_job
from app.learning.source_catalog import explicit_docx_source
from app.plugins.sources.source_coverage import parsing_batches, validate_suggestions
from app.storage.database import connect_database
from app.storage.ids import new_id
from app.storage.transactions import transaction

_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="source-refresh")
_lock = Lock()
_jobs = {}
REFRESH_COOLDOWN = timedelta(minutes=10)


def source_status(connection):
    from app.learning.source_status import saved_source_status
    rows = saved_source_status(connection)
    location = connection.execute('PRAGMA database_list').fetchone()[2]
    with _lock:
        for row in rows:
            job = _jobs.get((location, row['id']))
            row['running'] = row['sync_status'] in {'queued', 'running'} and bool(job and not job.done())
    return rows


def queue_source_refresh(connection, source_id=None, force=False, change_note='', request_key=None):
    require_plugin(connection, 'sources')
    if source_id:
        parent = connection.execute("SELECT root_source_id FROM source_tree_member WHERE source_id=? AND root_source_id!=? AND status='active' LIMIT 1", (source_id, source_id)).fetchone()
        source_id = parent[0] if parent and not explicit_docx_source(connection, source_id) else source_id
    location = connection.execute("PRAGMA database_list").fetchone()[2]
    now = datetime.now(UTC)
    sources = source_status(connection)
    if source_id and not any(source["id"] == source_id for source in sources):
        raise ValueError("没有找到启用的题源")
    selected = []
    for source in sources:
        if source_id and source['id'] != source_id:
            continue
        if not source_id and not explicit_docx_source(connection, source['id']) and connection.execute('SELECT 1 FROM source_tree_member WHERE source_id=? '
                                                'AND root_source_id!=? AND status=\'active\' LIMIT 1',
                                                (source['id'], source['id'])).fetchone():
            continue
        checked = datetime.fromisoformat(source['last_check_at']) if source['last_check_at'] else None
        if force or not checked or now - checked >= REFRESH_COOLDOWN:
            selected.append(source)
    if not request_key:
        request_key = new_id('alignment-request')
    if len(request_key) > 200:
        raise ValueError('请求标识过长')
    payload = {'source_id': source_id, 'force': bool(force), 'change_note': change_note}
    created = []
    with transaction(connection):
        prior = connection.execute('SELECT payload_hash FROM alignment_request WHERE request_key=?',
                                   (request_key,)).fetchone()
        if prior and prior['payload_hash'] != _payload_hash(payload):
            raise IdempotencyConflictError('request key was reused with different input')
        if not prior:
            stamp = now.isoformat()
            connection.execute('INSERT INTO alignment_request VALUES (?,?,?,?,?,?)',
                               (request_key, _payload_hash(payload), json.dumps(payload, ensure_ascii=False, sort_keys=True),
                                'accepted', stamp, stamp))
            for source in selected:
                active = connection.execute(
                    "SELECT id,status,summary_json FROM alignment_run WHERE source_id=? "
                    "AND status IN ('queued','running','recoverable') ORDER BY rowid DESC LIMIT 1",
                    (source['id'],),
                ).fetchone()
                if active:
                    run_id, reused = active['id'], 1
                    if active['status'] == 'recoverable':
                        frozen_note = json.loads(active['summary_json'] or '{}').get('change_note', '')
                        created.append((source['id'], run_id, frozen_note))
                else:
                    from app.plugins.sources.wiki_alignment import initial_alignment_summary
                    run_id, reused = new_id('alignment'), 0
                    summary = initial_alignment_summary(change_note)
                    connection.execute("INSERT INTO alignment_run(id,source_id,started_at,status,summary_json) "
                                       "VALUES (?,?,?,'queued',?)",
                                       (run_id, source['id'], stamp, json.dumps(summary, ensure_ascii=False)))
                    created.append((source['id'], run_id, change_note))
                connection.execute('INSERT INTO alignment_request_run VALUES (?,?,?,?)',
                                   (request_key, source['id'], run_id, reused))
        else:
            for row in connection.execute(
                "SELECT a.source_id,a.run_id,r.summary_json FROM alignment_request_run a "
                "JOIN alignment_run r ON r.id=a.run_id WHERE a.request_key=? AND r.status='recoverable'",
                (request_key,),
            ):
                note = json.loads(row['summary_json'] or '{}').get('change_note', '')
                created.append((row['source_id'], row['run_id'], note))
    for queued_source, run_id, frozen_note in created:
        _schedule_run(location, queued_source, run_id, frozen_note, runtime_token(connection))
    return alignment_request_status(connection, request_key, sources=sources)


def _schedule_run(location, source_id, run_id, change_note, owner_token):
    key = (location, source_id)
    with _lock:
        existing = _jobs.get(key)
        if existing and not existing.done():
            return
        future = _pool.submit(_refresh, location, source_id, run_id, change_note, owner_token)
        _jobs[key] = future
    # A completed future invokes its callback immediately. Register outside the lock.
    future.add_done_callback(partial(_forget_run, key))


def _forget_run(key, future):
    with _lock:
        if _jobs.get(key) is future:
            del _jobs[key]
    if not future.cancelled() and (error := future.exception()) is not None:
        logging.getLogger(__name__).error('Source refresh worker failed', exc_info=error)


def _refresh(location, source_id, run_id, change_note='', owner_token=None):
    connection = connect_database(location)
    try:
        if owner_token is None:
            owner_token = runtime_token(connection)
        require_plugin(connection, 'sources', expected_token=owner_token)
        with transaction(connection):
            require_plugin(connection, 'sources', expected_token=owner_token)
            claimed = connection.execute(
                "UPDATE alignment_run SET status='running',finished_at=NULL,error=NULL "
                "WHERE id=? AND source_id=? AND status IN ('queued','recoverable')",
                (run_id, source_id),
            ).rowcount
        if not claimed:
            return
        from app.plugins.sources.wiki_alignment import align_source_tree
        analyze = partial(analyze_alignment, owner_token=owner_token)
        align_source_tree(connection, source_id, analyze, change_note=change_note, run_id=run_id,
                          owner_token=owner_token)
    except PluginUnavailable:
        logging.getLogger(__name__).info('Source refresh retained for explicit recovery: %s', source_id)
    except Exception as error:
        logging.getLogger(__name__).exception("Source refresh failed: %s", source_id)
        with transaction(connection):
            require_plugin(connection, 'sources', expected_token=owner_token)
            connection.execute("UPDATE alignment_run SET status='failed',finished_at=?,error=? "
                               "WHERE id=? AND status='running'",
                               (datetime.now(UTC).isoformat(), str(error), run_id))
    finally:
        connection.close()


def alignment_request_status(connection, request_key, sources=None):
    request = connection.execute('SELECT * FROM alignment_request WHERE request_key=?', (request_key,)).fetchone()
    if not request:
        raise ValueError('没有找到这次对齐请求')
    rows = [dict(row) for row in connection.execute(
        "SELECT a.source_id,a.run_id,a.reused,r.status,r.summary_json,r.error FROM alignment_request_run a "
        "JOIN alignment_run r ON r.id=a.run_id WHERE a.request_key=? ORDER BY a.source_id", (request_key,))]
    terminal = all(row['status'] in {'complete', 'partial', 'failed'} for row in rows)
    status = 'complete' if terminal else 'recoverable' if any(row['status'] == 'recoverable' for row in rows) else 'running'
    return {'request_key': request_key, 'status': status, 'terminal': terminal, 'runs': rows,
            'used_cache': True,
            'refreshing': [row['source_id'] for row in rows if row['status'] not in {'complete', 'partial', 'failed'}],
            'sources': sources if sources is not None else source_status(connection)}




def analyze_alignment(connection, source_id, result, client=None, *, owner_token=None):
    """Every explicit alignment includes model analysis of all unresolved candidates."""
    if owner_token is None:
        owner_token = runtime_token(connection)
    require_plugin(connection, 'sources', expected_token=owner_token)
    count = connection.execute("SELECT COUNT(*) FROM parser_candidate WHERE source_id=? AND status='pending'", (source_id,)).fetchone()[0]
    analysis = {'status': 'running' if count else 'not_needed', 'total': count, 'processed': 0, 'suggestions': [], 'errors': []}
    result['analysis'] = analysis
    _save_summary(connection, result, owner_token=owner_token)
    try:
        payload = {'source_id': source_id, 'change_note': result.get('change_note', '')}
        batches = prepare_batches(connection, 'source_parsing', result['run_id'], payload,
                                  lambda: parsing_batches(connection, source_id, payload['change_note']))
    except PluginUnavailable:
        raise
    except Exception as error:
        logging.getLogger(__name__).exception('Source analysis plan could not be prepared: %s', source_id)
        analysis.update(status='partial', errors=[str(error)])
        _save_summary(connection, result, owner_token=owner_token)
        return analysis
    contexts = [json.loads(connection.execute('SELECT input_json FROM model_request WHERE job_id=?',
                                             (batch['job_id'],)).fetchone()[0]) for batch in batches]
    analysis['total'] = sum(len(context['candidates']) for context in contexts)
    for batch, context in zip(batches, contexts, strict=True):
        try:
            require_plugin(connection, 'sources', expected_token=owner_token)
            try:
                reply = run_module_job(connection, 'source_parsing', source_id, batch['key'], client)
            except ModelJobError as error:
                if not any(marker in str(error) for marker in ('JSON', '边界建议', '遗漏了部分候选')):
                    raise
                # One bounded format retry; preserve both requests for inspection.
                require_plugin(connection, 'sources', expected_token=owner_token)
                retry = prepare_format_retry(connection, 'source_parsing', batch)
                reply = run_module_job(connection, 'source_parsing', source_id, retry['key'], client)
            titles = {item['anchor_id']: item['title'] for item in context['candidates']}
            payload = parse_model_json(reply['response_text'])
            validate_suggestions(context, payload)
            items = payload['suggestions']
            analysis['suggestions'].extend({**item, 'title': titles[item['anchor_id']]} for item in items)
            analysis['processed'] += len(items)
        except PluginUnavailable:
            raise
        except Exception as error:
            logging.getLogger(__name__).exception("Source model analysis failed: %s", source_id)
            analysis['errors'].append(str(error))
            # A model-service failure should not make dozens of repeated calls.
            break
        finally:
            _save_summary(connection, result, owner_token=owner_token)
    analysis['status'] = 'partial' if analysis['errors'] else 'complete' if analysis['total'] else 'not_needed'
    _save_summary(connection, result, owner_token=owner_token)
    return analysis


def _save_summary(connection, result, *, owner_token):
    with transaction(connection):
        require_plugin(connection, 'sources', expected_token=owner_token)
        connection.execute("UPDATE sync_run SET summary_json=? WHERE id=?", (json.dumps(result, ensure_ascii=False), result['run_id']))
