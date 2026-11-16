
import sqlite3
from pathlib import Path

from app.core.ownership import register_plugin_ownership
from app.core.plugin_manifest import PluginManifest


def bind_test_runtime(connection):
    from fastapi.templating import Jinja2Templates

    from app.core.model_execution import run_module_job
    from app.core.plugin_runtime import application_registry, bind_runtime
    from app.learning.api import LearningAPI

    root = Path(__file__).resolve().parents[1] / 'app'
    registry = application_registry(connection, root / 'plugins', {
        'core.templates': Jinja2Templates(directory=root / 'templates'),
        'core.model': run_module_job, 'learning.public': LearningAPI(),
    })
    bind_runtime(connection, registry)
    return registry


def add_source(connection: sqlite3.Connection, source_id: str = "source-code") -> None:
    connection.execute(
        "INSERT INTO source(id, document_id, wiki_url, question_type) VALUES (?, ?, ?, 'code')",
        (source_id, f"document-{source_id}", f"https://example.test/{source_id}"),
    )
    connection.commit()


def remove_migrations_after(connection: sqlite3.Connection, version: int) -> None:
    """Remove newer additive schema objects before replaying an old migration."""
    if version < 33:
        connection.execute('DROP TRIGGER IF EXISTS theory_attempt_parent_frozen')
        connection.execute('DROP TABLE IF EXISTS theory_attempt_state')
        connection.execute('DROP TABLE IF EXISTS theory_task_design')
        connection.execute('DROP INDEX IF EXISTS task_design_version_key')
    if version < 32:
        connection.execute('DROP TABLE IF EXISTS daily_checkin')
        connection.execute('DROP TABLE IF EXISTS checkin_reminder')
    if version < 31:
        connection.execute('DROP TABLE IF EXISTS review_schedule_policy')
    if version < 29:
        connection.execute('DROP TABLE IF EXISTS career_knowledge_link')
    if version < 28:
        connection.execute('DROP TABLE IF EXISTS career_interview_feedback')
    if version < 27:
        connection.execute('DROP TABLE IF EXISTS career_interview_turn')
        connection.execute('DROP TABLE IF EXISTS career_interview_session')
    if version < 26:
        for table in ('career_claim_evidence','career_claim'):
            connection.execute(f'DROP TABLE IF EXISTS {table}')
        if version >= 25 and any(row[1]=='current_jd_version_id' for row in connection.execute('PRAGMA table_info(career_profile)')):
            connection.execute('ALTER TABLE career_profile DROP COLUMN current_jd_version_id')
        connection.execute('DROP TABLE IF EXISTS career_jd_version')
    if version < 25:
        for table in ('career_experience','career_profile','resume_version'):
            connection.execute(f'DROP TABLE IF EXISTS {table}')
    if version < 24:
        for table in ('wiki_topic_event', 'wiki_topic_citation', 'wiki_topic_relation',
                      'wiki_topic_question', 'wiki_topic_revision', 'wiki_topic'):
            connection.execute(f'DROP TABLE IF EXISTS {table}')
    if version < 23:
        connection.execute('DROP TABLE IF EXISTS source_display')
    if version < 22:
        connection.execute('DROP INDEX IF EXISTS model_job_owner')
        if any(row[1] == 'owner_plugin_id' for row in connection.execute('PRAGMA table_info(model_job)')):
            connection.execute('ALTER TABLE model_job DROP COLUMN owner_plugin_id')
    if version < 19:
        connection.execute('DROP TABLE IF EXISTS plugin_asset')
        connection.execute('DROP TABLE IF EXISTS plugin_registry')
    if version < 18:
        connection.execute("DROP TABLE IF EXISTS source_provenance")
    if version < 16:
        connection.execute("DROP TABLE IF EXISTS model_job_execution")
    if version < 15:
        columns = {row[1] for row in connection.execute("PRAGMA table_info(daily_plan)")}
        if "theory_scope_json" in columns:
            connection.execute("ALTER TABLE daily_plan DROP COLUMN theory_scope_json")
    if version < 14:
        connection.execute("DROP TABLE IF EXISTS mastery_assessment")
    if version < 13:
        connection.execute("DROP TABLE IF EXISTS alignment_request_run")
        connection.execute("DROP TABLE IF EXISTS alignment_request")


HEADERS = {"X-Requested-With": "learning-practice"}


def disable(connection, plugin_id):
    if not connection.execute('SELECT 1 FROM plugin_registry WHERE plugin_id=?', (plugin_id,)).fetchone():
        register_plugin_ownership(connection, PluginManifest(
            plugin_id, '0.1.0', f'app.plugins.{plugin_id}.plugin:build_plugin',
            (), (), (), (), (), (), (), Path('app/plugins', plugin_id).resolve()))
    connection.execute('UPDATE plugin_registry SET desired_enabled=0 WHERE plugin_id=?', (plugin_id,))
    connection.commit()
