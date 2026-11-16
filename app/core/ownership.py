"""Durable table and asset ownership, readable without any business plugin code."""

import json
import re
from datetime import UTC, datetime
from pathlib import PurePosixPath

from app.storage.ownership_schema import (
    CAREER_DOSSIER_TABLES,
    CAREER_INTERVIEW_TABLES,
    CAREER_PROFILE_TABLES,
    LEARNING_TABLES_V19,
    SOURCES_TABLES_V20,
    TABLES_V19,
    THEORY_DESIGN_TABLES_V33,
    WIKI_TABLES,
)
from app.storage.transactions import atomic


class OwnershipError(RuntimeError):
    """Saved ownership cannot safely identify all retained data."""


NAME = re.compile(r'[a-z][a-z0-9_]{0,62}\Z')
SNAPSHOT_FIELDS = {'id', 'version', 'contract_version', 'owns_tables', 'asset_prefixes', 'model_purposes'}


def safe_relative_path(value):
    return (isinstance(value, str) and bool(value) and not any(char in value for char in '\\:<>"|?*')
            and not value.startswith('.env') and 'secret' not in value.lower()
            and not any(ord(char) < 32 for char in value) and not value.startswith('/')
            and value != '.' and PurePosixPath(value).as_posix() == value
            and all(part not in {'.', '..'} and part.rstrip(' .') == part
                    and not re.fullmatch(r'(?i:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\..*)?', part)
                    for part in value.split('/')))


def validate_snapshot(value, plugin_id):
    if (not isinstance(value, dict) or set(value) != SNAPSHOT_FIELDS or value.get('id') != plugin_id
            or not isinstance(plugin_id, str) or not NAME.fullmatch(plugin_id)
            or value.get('contract_version') != 1 or type(value['contract_version']) is not int
            or not isinstance(value.get('version'), str) or not 1 <= len(value['version']) <= 100):
        raise OwnershipError('invalid saved plugin ownership snapshot')
    for field in ('owns_tables', 'model_purposes', 'asset_prefixes'):
        names = value.get(field)
        if not isinstance(names, list) or any(not isinstance(name, str) for name in names):
            raise OwnershipError('invalid saved ownership list')
        if len(names) != len(set(names)):
            raise OwnershipError('duplicate saved ownership entry')
        for name in names:
            valid = (safe_relative_path(name) and name.split('/')[0] == plugin_id
                     if field == 'asset_prefixes' else NAME.fullmatch(name))
            if not valid or (field == 'asset_prefixes' and name.split('/')[0] in {'media', 'backups'}):
                raise OwnershipError('unsafe table, purpose or asset ownership')
    return value


def ownership_snapshots(connection):
    result, table_owners, prefixes, purposes = {}, {}, {}, {}
    for row in connection.execute('SELECT plugin_id,manifest_snapshot_json FROM plugin_registry'):
        try:
            value = validate_snapshot(json.loads(row[1]), row[0])
        except (ValueError, TypeError) as error:
            raise OwnershipError('invalid saved plugin ownership JSON') from error
        result[row[0]] = value
        for field, owners in (('owns_tables', table_owners), ('model_purposes', purposes)):
            for name in value[field]:
                if name in owners:
                    raise OwnershipError(f'duplicate saved {field} owner')
                owners[name] = row[0]
        for prefix in value['asset_prefixes']:
            if any(prefix != existing and prefix.casefold() == existing.casefold() for existing in prefixes):
                raise OwnershipError('case-insensitive asset prefix collision')
            if any((prefix == existing or prefix.startswith(existing + '/') or existing.startswith(prefix + '/'))
                   and owner != row[0] for existing, owner in prefixes.items()):
                raise OwnershipError('overlapping saved asset ownership')
            prefixes[prefix] = row[0]
    return result


def owned_table_counts(connection, required_tables=()):
    snapshots = ownership_snapshots(connection)
    if not {'core', 'learning'} <= snapshots.keys():
        raise OwnershipError('core and learning ownership records are required')
    owned = {table for item in snapshots.values() for table in item['owns_tables']}
    actual = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
    if owned != actual or not set(required_tables) <= actual:
        raise OwnershipError('saved ownership has missing or unregistered tables')
    # Identifiers were validated above; quoting still avoids SQL keyword ambiguity.
    return {table: connection.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0] for table in sorted(owned)}


@atomic
def register_existing_ownership(connection):
    """Frozen migration-19 baseline; later migrations register their own additions."""
    for plugin_id, tables in (('learning', LEARNING_TABLES_V19), ('core', TABLES_V19 - LEARNING_TABLES_V19)):
        snapshot = {'id': plugin_id, 'version': '1.0.0', 'contract_version': 1,
                    'owns_tables': sorted(tables), 'asset_prefixes': [], 'model_purposes': []}
        _save_snapshot(connection, snapshot)


@atomic
def register_source_ownership(connection):
    """Published migration-20 transfer, with no dependency on source plugin code."""
    snapshots = ownership_snapshots(connection)
    for owner in ('core', 'learning'):
        value = snapshots[owner]
        value['owns_tables'] = sorted(set(value['owns_tables']) - SOURCES_TABLES_V20)
        connection.execute('UPDATE plugin_registry SET manifest_snapshot_json=?,revision=revision+1 WHERE plugin_id=?',
                           (json.dumps(value, sort_keys=True, separators=(',', ':')), owner))
    _save_snapshot(connection, {'id': 'sources', 'version': '0.1.0', 'contract_version': 1,
                                'owns_tables': sorted(SOURCES_TABLES_V20), 'asset_prefixes': [],
                                'model_purposes': ['source_parsing']})
    owned_table_counts(connection, TABLES_V19)


@atomic
def register_entry_ownership(connection):
    """Published migration-21 transfer; no imports from removable page code."""
    snapshots = ownership_snapshots(connection)
    value = snapshots['core']
    value['owns_tables'] = sorted(set(value['owns_tables']) - {'free_practice_batch'})
    connection.execute('UPDATE plugin_registry SET manifest_snapshot_json=?,revision=revision+1 WHERE plugin_id=?',
                       (json.dumps(value, sort_keys=True, separators=(',', ':')), 'core'))
    for plugin_id in ('today', 'free_practice', 'review'):
        _save_snapshot(connection, {'id': plugin_id, 'version': '0.1.0', 'contract_version': 1,
                                    'owns_tables': ['free_practice_batch'] if plugin_id == 'free_practice' else [],
                                    'asset_prefixes': [], 'model_purposes': ['practice_generation', 'practice_selection']
                                    if plugin_id == 'free_practice' else []})
    owned_table_counts(connection, TABLES_V19)


@atomic
def register_model_ownership(connection):
    """Published migration-22 ownership; retained when workflow code is absent."""
    snapshots = ownership_snapshots(connection)
    value = snapshots['core']
    value['owns_tables'] = sorted(set(value['owns_tables']) - {'evaluation_job_target', 'interview_setup'})
    connection.execute('UPDATE plugin_registry SET manifest_snapshot_json=?,revision=revision+1 WHERE plugin_id=?',
                       (json.dumps(value, sort_keys=True, separators=(',', ':')), 'core'))
    for plugin_id, tables, purposes in (
        ('assessment', [], ['theory_evaluation', 'question_quality']),
        ('knowledge_interview', ['interview_setup'], ['interview_preparation', 'interview_followup',
                                                   'interview_feedback', 'interview_review', 'interview_reference']),
        ('reflection', [], ['daily_reflection']),
    ):
        _save_snapshot(connection, {'id': plugin_id, 'version': '0.1.0', 'contract_version': 1,
                                    'owns_tables': tables, 'asset_prefixes': [], 'model_purposes': purposes})
    learning = snapshots['learning']
    learning['owns_tables'] = sorted(set(learning['owns_tables']) | {'evaluation_job_target'})
    connection.execute('UPDATE plugin_registry SET manifest_snapshot_json=?,revision=revision+1 WHERE plugin_id=?',
                       (json.dumps(learning, sort_keys=True, separators=(',', ':')), 'learning'))
    for plugin_id, snapshot in ownership_snapshots(connection).items():
        for purpose in snapshot['model_purposes']:
            connection.execute('UPDATE model_job SET owner_plugin_id=? WHERE purpose=?', (plugin_id, purpose))
    connection.execute("UPDATE model_job SET status='failed',error='未知模型purpose，模块不可用，未恢复执行' "
                       'WHERE owner_plugin_id IS NULL AND status!=\'complete\'')
    owned_table_counts(connection, TABLES_V19)


def purpose_owner(connection, purpose):
    for plugin_id, snapshot in ownership_snapshots(connection).items():
        if purpose in snapshot['model_purposes']:
            return plugin_id
    raise OwnershipError('unknown model purpose')


@atomic
def register_source_display_ownership(connection):
    """Migration 23 retains source aliases even when source code is absent."""
    snapshot = ownership_snapshots(connection)['sources']
    snapshot['owns_tables'] = sorted(set(snapshot['owns_tables']) | {'source_display'})
    _save_snapshot(connection, snapshot)


@atomic
def register_wiki_ownership(connection):
    """Migration 24 retains Wiki data independently of removable Python code."""
    _save_snapshot(connection, {'id': 'wiki', 'version': '0.1.0', 'contract_version': 1,
                                'owns_tables': sorted(WIKI_TABLES), 'asset_prefixes': [],
                                'model_purposes': []})


@atomic
def register_career_profile_ownership(connection):
    """Migration 25 retains manual experience versions and optional original PDF."""
    _save_snapshot(connection, {'id':'career','version':'0.1.0','contract_version':1,
                                'owns_tables':sorted(CAREER_PROFILE_TABLES),
                                'asset_prefixes':['career/assets'],'model_purposes':[]})


@atomic
def register_career_dossier_ownership(connection):
    """Migration 26 retains claims, evidence and immutable JD versions."""
    _save_snapshot(connection, {'id':'career','version':'0.1.0','contract_version':1,
                                'owns_tables':sorted(CAREER_PROFILE_TABLES | CAREER_DOSSIER_TABLES),
                                'asset_prefixes':['career/assets'],'model_purposes':[]})


@atomic
def register_plugin_ownership(connection, manifest):
    snapshot = {name: getattr(manifest, name) for name in SNAPSHOT_FIELDS}
    for field in ('owns_tables', 'asset_prefixes', 'model_purposes'):
        snapshot[field] = list(snapshot[field])
    validate_snapshot(snapshot, manifest.id)
    for table in snapshot['owns_tables']:
        if not connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
            raise OwnershipError('declared table has not been created by a migration')
    existing = ownership_snapshots(connection)
    for other_id, other in existing.items():
        if other_id != manifest.id and set(other['owns_tables']) & set(snapshot['owns_tables']):
            raise OwnershipError('table is already owned by another module')
        if other_id != manifest.id and set(other['model_purposes']) & set(snapshot['model_purposes']):
            raise OwnershipError('model purpose is already owned by another module')
    _save_snapshot(connection, snapshot)
    ownership_snapshots(connection)


def _save_snapshot(connection, snapshot):
    plugin_id = snapshot['id']
    for field in ('owns_tables', 'asset_prefixes', 'model_purposes'):
        snapshot[field] = sorted(snapshot[field])
    row = connection.execute('SELECT manifest_snapshot_json FROM plugin_registry WHERE plugin_id=?', (plugin_id,)).fetchone()
    if row:
        previous = validate_snapshot(json.loads(row[0]), plugin_id)
        for field in ('owns_tables', 'asset_prefixes', 'model_purposes'):
            snapshot[field] = sorted(set(previous[field]) | set(snapshot[field]))
    encoded = json.dumps(snapshot, sort_keys=True, separators=(',', ':'))
    if row and json.loads(row[0]) == snapshot:
        return
    connection.execute(
        'INSERT INTO plugin_registry(plugin_id,desired_enabled,revision,manifest_snapshot_json,registered_at) '
        'VALUES (?,1,1,?,?) ON CONFLICT(plugin_id) DO UPDATE SET '
        'manifest_snapshot_json=excluded.manifest_snapshot_json,revision=plugin_registry.revision+1',
        (plugin_id, encoded, datetime.now(UTC).isoformat()),
    )


@atomic
def register_career_interview_ownership(connection):
    """Migration 27 retains independent project sessions when code is absent."""
    _save_snapshot(connection, {'id':'career_interview','version':'0.1.0','contract_version':1,
                                'owns_tables':['career_interview_session','career_interview_turn'],
                                'asset_prefixes':[],'model_purposes':['career_opening']})


@atomic
def register_career_feedback_ownership(connection):
    """Migration 28 retains feedback and all three declared model purposes."""
    _save_snapshot(connection, {'id':'career_interview','version':'0.1.0','contract_version':1,
                                'owns_tables':sorted(CAREER_INTERVIEW_TABLES),'asset_prefixes':[],
                                'model_purposes':['career_opening','career_followup','career_feedback']})


@atomic
def register_career_wiki_ownership(connection):
    """Migration 29 retains human-adopted links without bridge code."""
    _save_snapshot(connection, {'id':'career_wiki','version':'0.1.0','contract_version':1,
                                'owns_tables':['career_knowledge_link'],'asset_prefixes':[],
                                'model_purposes':[]})


@atomic
def register_review_schedule_ownership(connection):
    """Migration 31 retains scheduling policy without any review page plugin."""
    snapshot = ownership_snapshots(connection)['learning']
    snapshot['owns_tables'] = sorted(set(snapshot['owns_tables']) | {'review_schedule_policy'})
    _save_snapshot(connection, snapshot)


@atomic
def register_checkin_ownership(connection):
    """Daily check-ins survive optional page removal and full restoration."""
    snapshot = ownership_snapshots(connection)['learning']
    snapshot['owns_tables'] = sorted(set(snapshot['owns_tables']) | {'daily_checkin', 'checkin_reminder'})
    _save_snapshot(connection, snapshot)


@atomic
def register_theory_design_ownership(connection):
    """Migration 33 keeps theory progress readable without assessment code."""
    snapshots = ownership_snapshots(connection)
    learning, assessment = snapshots['learning'], snapshots['assessment']
    learning['owns_tables'] = sorted(set(learning['owns_tables']) | THEORY_DESIGN_TABLES_V33)
    assessment['model_purposes'] = sorted(set(assessment['model_purposes']) | {
        'theory_question_design', 'theory_design_review',
    })
    _save_snapshot(connection, learning)
    _save_snapshot(connection, assessment)
    owned_table_counts(connection, THEORY_DESIGN_TABLES_V33)
