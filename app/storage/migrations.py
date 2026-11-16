"""Additive migrations preserve existing task and answer references."""

import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from app.storage.theory_design_schema import MIGRATION_33
from app.storage.transactions import transaction

CURRENT_VERSION = 33
MIGRATION_2 = [
    ("CREATE TABLE answer_exposure (attempt_id TEXT NOT NULL REFERENCES attempt(id),"
     "happened_at TEXT NOT NULL, PRIMARY KEY(attempt_id,happened_at))"),
    ("CREATE TABLE source_sync_state (source_id TEXT PRIMARY KEY REFERENCES source(id), "
     "snapshot_id TEXT NOT NULL REFERENCES source_snapshot(id))"),
    ("CREATE TABLE version_resources (version_id TEXT PRIMARY KEY REFERENCES question_version(id), "
     "reference_ids_json TEXT NOT NULL DEFAULT '[]', materials_json TEXT NOT NULL DEFAULT '[]')"),
    ("CREATE TABLE candidate_resolution (candidate_id TEXT PRIMARY KEY REFERENCES parser_candidate(id), "
     "question_id TEXT NOT NULL REFERENCES question(id))"),
    "DROP INDEX task_pending_question",
    ("CREATE UNIQUE INDEX task_pending_question ON task(plan_id,question_id,question_version_id) "
     "WHERE status IN ('pending','in_progress')"),
]
MIGRATION_3 = [
    ("CREATE TABLE question_exposure (question_id TEXT NOT NULL REFERENCES question(id), "
     "happened_at TEXT NOT NULL, PRIMARY KEY(question_id,happened_at))"),
    ("CREATE TABLE llm_module_settings (module TEXT PRIMARY KEY, provider TEXT NOT NULL, "
     "model TEXT NOT NULL, prompt TEXT NOT NULL, max_tokens INTEGER NOT NULL, updated_at TEXT NOT NULL)"),
    ("CREATE TABLE model_request (job_id TEXT PRIMARY KEY REFERENCES model_job(id), module TEXT NOT NULL, "
     "config_json TEXT NOT NULL, input_json TEXT NOT NULL, prompt_hash TEXT NOT NULL, response_text TEXT)"),
]
MIGRATION_4 = ["ALTER TABLE model_request ADD COLUMN response_model TEXT"]
MIGRATION_5 = [
    ("CREATE TABLE evaluation_job_target (job_id TEXT PRIMARY KEY REFERENCES model_job(id), "
     "attempt_id TEXT NOT NULL REFERENCES attempt(id))"),
    ("INSERT INTO evaluation_job_target SELECT j.id,a.id FROM model_job j JOIN attempt a "
     "ON j.business_key='evaluation:'||a.id WHERE j.purpose='theory_evaluation'"),
    "CREATE INDEX evaluation_job_attempt ON evaluation_job_target(attempt_id)",
    "CREATE TABLE provider_cooldown (provider TEXT PRIMARY KEY, retry_at TEXT NOT NULL)",
]
MIGRATION_6 = [
    ("CREATE TABLE source_tree_member(root_source_id TEXT NOT NULL REFERENCES source(id),node_token TEXT NOT NULL,"
     "source_id TEXT REFERENCES source(id),obj_type TEXT NOT NULL,title TEXT NOT NULL,path TEXT NOT NULL,"
     "status TEXT NOT NULL DEFAULT 'active',missing_count INTEGER NOT NULL DEFAULT 0,"
     "PRIMARY KEY(root_source_id,node_token))"),
    ("CREATE TABLE alignment_run(id TEXT PRIMARY KEY,source_id TEXT NOT NULL REFERENCES source(id),"
     "started_at TEXT NOT NULL,finished_at TEXT,status TEXT NOT NULL,summary_json TEXT NOT NULL DEFAULT '{}',error TEXT)"),
]


MIGRATION_7 = ["CREATE TABLE interview_setup(session_id TEXT PRIMARY KEY REFERENCES interview_session(id), job_focus TEXT NOT NULL)"]

MIGRATION_8 = [
    ("CREATE TABLE question_derivation(question_id TEXT PRIMARY KEY REFERENCES question(id), "
     "base_version_id TEXT NOT NULL REFERENCES question_version(id), model_job_id TEXT NOT NULL REFERENCES model_job(id))"),
]

MIGRATION_9 = [
    ("CREATE TABLE interview_derivation(question_id TEXT PRIMARY KEY REFERENCES question(id), "
     "parent_question_id TEXT NOT NULL REFERENCES question(id), session_id TEXT NOT NULL REFERENCES interview_session(id), "
     "turn_id TEXT REFERENCES interview_turn(id), reference_verified INTEGER NOT NULL DEFAULT 0, "
     "UNIQUE(session_id,turn_id))"),
    "CREATE INDEX task_question_history ON task(question_id,created_at)",
    "CREATE INDEX attempt_activity_history ON attempt(activity_date,submitted_at)",
    "CREATE INDEX interview_turn_session ON interview_turn(session_id,created_at)",
]


MIGRATION_10 = [
    ("CREATE TABLE free_practice_batch(id TEXT PRIMARY KEY,request_key TEXT NOT NULL UNIQUE,"
     "question_type TEXT NOT NULL CHECK(question_type IN ('code','theory')),payload_json TEXT NOT NULL,"
     "plan_id TEXT NOT NULL REFERENCES daily_plan(id),status TEXT NOT NULL "
     "CHECK(status IN ('queued','running','complete','failed','interrupted')),result_json TEXT,error TEXT,"
     "created_at TEXT NOT NULL,updated_at TEXT NOT NULL)"),
    "CREATE UNIQUE INDEX free_batch_active_kind ON free_practice_batch(question_type) WHERE status IN ('queued','running')",
]


MIGRATION_11 = [
    ("CREATE TABLE reference_correction(version_id TEXT PRIMARY KEY REFERENCES question_version(id),"
     "content TEXT NOT NULL,sources_json TEXT NOT NULL,created_at TEXT NOT NULL)"),
]

MIGRATION_12 = [
    ("CREATE TABLE reference_verification(version_id TEXT PRIMARY KEY REFERENCES question_version(id),"
     "verified INTEGER NOT NULL CHECK(verified IN (0,1)),evidence TEXT NOT NULL,created_at TEXT NOT NULL)"),
    ("INSERT INTO reference_verification SELECT q.current_version_id,d.reference_verified,"
     "'Migrated explicit user verification',q.created_at FROM interview_derivation d "
     "JOIN question q ON q.id=d.question_id WHERE q.current_version_id IS NOT NULL"),
    ("CREATE TABLE reference_correction_history(id TEXT PRIMARY KEY,version_id TEXT NOT NULL REFERENCES question_version(id),"
     "content TEXT NOT NULL,sources_json TEXT NOT NULL,created_at TEXT NOT NULL)"),
    ("INSERT INTO reference_correction_history SELECT 'legacy:'||version_id,version_id,content,sources_json,created_at "
     "FROM reference_correction"),
]

MIGRATION_13 = [
    ("CREATE TABLE alignment_request(request_key TEXT PRIMARY KEY,payload_hash TEXT NOT NULL,"
     "payload_json TEXT NOT NULL,status TEXT NOT NULL,created_at TEXT NOT NULL,updated_at TEXT NOT NULL)"),
    ("CREATE TABLE alignment_request_run(request_key TEXT NOT NULL REFERENCES alignment_request(request_key),"
     "source_id TEXT NOT NULL REFERENCES source(id),run_id TEXT NOT NULL REFERENCES alignment_run(id),"
     "reused INTEGER NOT NULL DEFAULT 0 CHECK(reused IN (0,1)),PRIMARY KEY(request_key,source_id))"),
    "CREATE INDEX alignment_request_run_id ON alignment_request_run(run_id)",
]

MIGRATION_14 = [
    ("CREATE TABLE mastery_assessment(id TEXT PRIMARY KEY,question_id TEXT NOT NULL REFERENCES question(id),"
     "review_basis_id TEXT NOT NULL REFERENCES review_basis(id),attempt_id TEXT REFERENCES attempt(id),"
     "level TEXT NOT NULL CHECK(level IN ('unknown','vague','partial')),request_key TEXT NOT NULL UNIQUE,"
     "created_at TEXT NOT NULL)"),
    "CREATE INDEX mastery_assessment_current ON mastery_assessment(question_id,review_basis_id,created_at)",
    "CREATE INDEX mastery_assessment_attempt ON mastery_assessment(attempt_id)",
]

MIGRATION_15 = [
    "ALTER TABLE daily_plan ADD COLUMN theory_scope_json TEXT NOT NULL DEFAULT '{}'",
]

MIGRATION_16 = [
    ("CREATE TABLE model_job_execution(job_id TEXT PRIMARY KEY REFERENCES model_job(id),"
     "execution_id TEXT NOT NULL,started_at TEXT NOT NULL,heartbeat_at TEXT NOT NULL,"
     "lease_expires_at TEXT NOT NULL,deadline_at TEXT NOT NULL)"),
]

MIGRATION_17 = [
    ("CREATE TABLE source_dependency_next (id TEXT PRIMARY KEY,"
     "source_id TEXT NOT NULL REFERENCES source(id),"
     "kind TEXT NOT NULL CHECK(kind IN ('media','sheet','table')),"
     "token TEXT NOT NULL,subresource_id TEXT,revision TEXT,content_hash TEXT,"
     "status TEXT NOT NULL DEFAULT 'pending',last_error TEXT,"
     "UNIQUE(source_id,kind,token,subresource_id))"),
    ("INSERT INTO source_dependency_next SELECT id,source_id,kind,token,subresource_id,"
     "revision,content_hash,status,last_error FROM source_dependency"),
    "DROP TABLE source_dependency",
    "ALTER TABLE source_dependency_next RENAME TO source_dependency",
]

MIGRATION_18 = [
    ("CREATE TABLE source_provenance (source_id TEXT PRIMARY KEY REFERENCES source(id),"
     "origin TEXT NOT NULL CHECK(origin IN ('explicit','discovered','legacy_unknown')))"),
    ("INSERT INTO source_provenance SELECT s.id,CASE WHEN "
     "INSTR(s.wiki_url,'/docx/')>0 OR "
     "NOT EXISTS(SELECT 1 FROM source_tree_member m WHERE m.source_id=s.id AND m.root_source_id!=s.id) OR "
     "EXISTS(SELECT 1 FROM alignment_run a WHERE a.source_id=s.id) "
     "THEN 'explicit' ELSE 'legacy_unknown' END FROM source s"),
]


MIGRATION_19 = [
    ('CREATE TABLE IF NOT EXISTS plugin_registry (plugin_id TEXT PRIMARY KEY,'
     'desired_enabled INTEGER NOT NULL CHECK(desired_enabled IN (0,1)),'
     'revision INTEGER NOT NULL CHECK(revision>=1),manifest_snapshot_json TEXT NOT NULL,registered_at TEXT NOT NULL)'),
    ('CREATE TABLE IF NOT EXISTS plugin_asset (id TEXT PRIMARY KEY,'
     'plugin_id TEXT NOT NULL REFERENCES plugin_registry(plugin_id),relative_path TEXT NOT NULL UNIQUE,'
     'sha256 TEXT NOT NULL CHECK(length(sha256)=64),byte_size INTEGER NOT NULL CHECK(byte_size>=0),'
     "kind TEXT NOT NULL CHECK(kind='resume'),created_at TEXT NOT NULL)"),
    'CREATE INDEX IF NOT EXISTS plugin_asset_owner ON plugin_asset(plugin_id,created_at)',
    ("CREATE TRIGGER IF NOT EXISTS plugin_asset_immutable_update BEFORE UPDATE ON plugin_asset "
     "BEGIN SELECT RAISE(ABORT,'registered assets are immutable'); END"),
    ("CREATE TRIGGER IF NOT EXISTS plugin_asset_immutable_delete BEFORE DELETE ON plugin_asset "
     "BEGIN SELECT RAISE(ABORT,'registered assets are immutable'); END"),
]


MIGRATION_22 = [
    'ALTER TABLE model_job ADD COLUMN owner_plugin_id TEXT REFERENCES plugin_registry(plugin_id)',
    'CREATE INDEX model_job_owner ON model_job(owner_plugin_id,status)',
]

MIGRATION_23 = [
    ('CREATE TABLE source_display(source_id TEXT PRIMARY KEY REFERENCES source(id),'
     'alias TEXT NOT NULL CHECK(length(alias)<=100),revision INTEGER NOT NULL CHECK(revision>=1),updated_at TEXT NOT NULL)'),
]


MIGRATION_24 = [
    ('CREATE TABLE wiki_topic(id TEXT PRIMARY KEY NOT NULL,parent_id TEXT REFERENCES wiki_topic(id),'
     'title TEXT NOT NULL CHECK(length(trim(title)) BETWEEN 1 AND 200),sort_order INTEGER NOT NULL,'
     'archived INTEGER NOT NULL DEFAULT 0 CHECK(archived IN (0,1)),version INTEGER NOT NULL CHECK(version>=1),'
     'current_revision_id TEXT REFERENCES wiki_topic_revision(id),CHECK(parent_id IS NULL OR parent_id!=id))'),
    ('CREATE TABLE wiki_topic_revision(id TEXT PRIMARY KEY NOT NULL,topic_id TEXT NOT NULL REFERENCES wiki_topic(id),'
     "body_text TEXT NOT NULL CHECK(length(body_text)<=100000),origin TEXT NOT NULL CHECK(origin='manual'),"
     'created_at TEXT NOT NULL,sealed INTEGER NOT NULL CHECK(sealed IN (0,1)))'),
    ('CREATE TABLE wiki_topic_question(topic_id TEXT NOT NULL REFERENCES wiki_topic(id),'
     'question_id TEXT NOT NULL REFERENCES question(id),origin TEXT NOT NULL CHECK(length(origin) BETWEEN 1 AND 100),'
     'source_path_at_link TEXT NOT NULL CHECK(length(source_path_at_link)<=2000),'
     'active INTEGER NOT NULL CHECK(active IN (0,1)),created_at TEXT NOT NULL,updated_at TEXT NOT NULL,'
     'PRIMARY KEY(topic_id,question_id))'),
    ('CREATE TABLE wiki_topic_relation(from_topic_id TEXT NOT NULL REFERENCES wiki_topic(id),'
     'to_topic_id TEXT NOT NULL REFERENCES wiki_topic(id),'
     "kind TEXT NOT NULL CHECK(kind IN ('related','prerequisite')),PRIMARY KEY(from_topic_id,to_topic_id,kind),"
     "CHECK(from_topic_id!=to_topic_id),CHECK(kind!='related' OR from_topic_id<to_topic_id))"),
    ('CREATE TABLE wiki_topic_citation(revision_id TEXT NOT NULL REFERENCES wiki_topic_revision(id),'
     "position INTEGER NOT NULL CHECK(position>=0),kind TEXT NOT NULL CHECK(kind IN ('question_version','source','url')),"
     'question_version_id TEXT REFERENCES question_version(id),source_id TEXT REFERENCES source(id),url TEXT,'
     'label TEXT NOT NULL CHECK(length(label) BETWEEN 1 AND 200),PRIMARY KEY(revision_id,position),'
     "CHECK((kind='question_version' AND question_version_id IS NOT NULL AND source_id IS NULL AND url IS NULL) OR "
     "(kind='source' AND source_id IS NOT NULL AND question_version_id IS NULL AND url IS NULL) OR "
     "(kind='url' AND url IS NOT NULL AND length(url)<=2000 AND source_id IS NULL AND question_version_id IS NULL)))"),
    ('CREATE TABLE wiki_topic_event(id TEXT PRIMARY KEY NOT NULL,topic_id TEXT NOT NULL REFERENCES wiki_topic(id),'
     'action TEXT NOT NULL CHECK(length(action) BETWEEN 1 AND 100),'
     'details_json TEXT NOT NULL CHECK(json_valid(details_json) AND length(details_json)<=8000),created_at TEXT NOT NULL)'),
    'CREATE INDEX wiki_topic_parent ON wiki_topic(parent_id,archived,sort_order,title)',
    'CREATE INDEX wiki_revision_topic ON wiki_topic_revision(topic_id,created_at)',
    'CREATE INDEX wiki_question_backlink ON wiki_topic_question(question_id,active,topic_id)',
    'CREATE INDEX wiki_relation_reverse ON wiki_topic_relation(to_topic_id,kind)',
    'CREATE INDEX wiki_citation_question ON wiki_topic_citation(question_version_id)',
    'CREATE INDEX wiki_citation_source ON wiki_topic_citation(source_id)',
    'CREATE INDEX wiki_event_topic ON wiki_topic_event(topic_id,created_at)',
    *[(f'CREATE TRIGGER {table}_replace BEFORE INSERT ON {table} WHEN EXISTS '
       f'(SELECT 1 FROM {table} WHERE id=NEW.id) '
       "BEGIN SELECT RAISE(ABORT,'Wiki identities cannot be replaced'); END")
      for table in ('wiki_topic', 'wiki_topic_revision', 'wiki_topic_event')],
    ("CREATE TRIGGER wiki_parent_cycle BEFORE UPDATE OF parent_id ON wiki_topic WHEN NEW.parent_id IS NOT NULL "
     "BEGIN SELECT RAISE(ABORT,'Wiki parent cycle') WHERE NEW.id IN "
     '(WITH RECURSIVE ancestors(id) AS (SELECT NEW.parent_id UNION SELECT t.parent_id FROM wiki_topic t '
     'JOIN ancestors a ON t.id=a.id WHERE t.parent_id IS NOT NULL) SELECT id FROM ancestors); END'),
    ("CREATE TRIGGER wiki_revision_target BEFORE UPDATE OF current_revision_id ON wiki_topic "
     "WHEN NEW.current_revision_id IS NOT NULL BEGIN SELECT RAISE(ABORT,'Wiki revision topic mismatch') "
     'WHERE NOT EXISTS(SELECT 1 FROM wiki_topic_revision WHERE id=NEW.current_revision_id AND topic_id=NEW.id AND sealed=1); END'),
    ("CREATE TRIGGER wiki_revision_insert_target BEFORE INSERT ON wiki_topic WHEN NEW.current_revision_id IS NOT NULL "
     "BEGIN SELECT RAISE(ABORT,'Wiki revision topic mismatch') WHERE NOT EXISTS"
     '(SELECT 1 FROM wiki_topic_revision WHERE id=NEW.current_revision_id AND topic_id=NEW.id AND sealed=1); END'),
    ('CREATE TRIGGER wiki_citation_frozen_insert BEFORE INSERT ON wiki_topic_citation WHEN '
     '(SELECT sealed FROM wiki_topic_revision WHERE id=NEW.revision_id)=1 '
     "BEGIN SELECT RAISE(ABORT,'Wiki citations are frozen'); END"),
    ('CREATE TRIGGER wiki_revision_seal BEFORE UPDATE ON wiki_topic_revision WHEN NOT '
     '(OLD.sealed=0 AND NEW.sealed=1 AND NEW.id IS OLD.id AND NEW.topic_id IS OLD.topic_id '
     'AND NEW.body_text IS OLD.body_text AND NEW.origin IS OLD.origin AND NEW.created_at IS OLD.created_at) '
     "BEGIN SELECT RAISE(ABORT,'Wiki revision is immutable'); END"),
    ("CREATE TRIGGER wiki_prerequisite_cycle BEFORE INSERT ON wiki_topic_relation WHEN NEW.kind='prerequisite' "
     "BEGIN SELECT RAISE(ABORT,'Wiki prerequisite cycle') WHERE NEW.from_topic_id IN "
     '(WITH RECURSIVE reachable(id) AS (SELECT NEW.to_topic_id UNION SELECT r.to_topic_id FROM wiki_topic_relation r '
     "JOIN reachable a ON r.from_topic_id=a.id WHERE r.kind='prerequisite') SELECT id FROM reachable); END"),
    ("CREATE TRIGGER wiki_relation_immutable BEFORE UPDATE ON wiki_topic_relation "
     "BEGIN SELECT RAISE(ABORT,'replace relations explicitly'); END"),
    *[(f'CREATE TRIGGER {table}_{operation.lower()} BEFORE {operation} ON {table} '
       "BEGIN SELECT RAISE(ABORT,'Wiki evidence is immutable'); END")
      for table in ('wiki_topic_revision', 'wiki_topic_citation', 'wiki_topic_event')
      for operation in ('UPDATE', 'DELETE') if table != 'wiki_topic_revision' or operation == 'DELETE'],
]


MIGRATION_25 = [
    ('CREATE TABLE resume_version(id TEXT PRIMARY KEY NOT NULL,'
     'parent_version_id TEXT REFERENCES resume_version(id),asset_id TEXT REFERENCES plugin_asset(id),'
     'text TEXT NOT NULL CHECK(length(text) BETWEEN 1 AND 100000),text_hash TEXT NOT NULL CHECK(length(text_hash)=64),'
     "experiences_json TEXT NOT NULL CHECK(json_valid(experiences_json) AND json_type(experiences_json)='array' AND length(experiences_json)<=600000),"
     'experience_hash TEXT NOT NULL CHECK(length(experience_hash)=64),confirmed_at TEXT NOT NULL,created_at TEXT NOT NULL,'
     'CHECK(parent_version_id IS NULL OR parent_version_id!=id))'),
    ('CREATE TABLE career_profile(id INTEGER PRIMARY KEY CHECK(id=1),'
     'current_resume_version_id TEXT REFERENCES resume_version(id),resume_asset_id TEXT REFERENCES plugin_asset(id),'
     'resume_original_name TEXT CHECK(resume_original_name IS NULL OR length(resume_original_name) BETWEEN 1 AND 200),'
     "focus_json TEXT NOT NULL DEFAULT '[]' CHECK(json_valid(focus_json) AND json_type(focus_json)='array' AND length(focus_json)<=2000),"
     'revision INTEGER NOT NULL DEFAULT 0 CHECK(revision>=0),'
     'CHECK((resume_asset_id IS NULL AND resume_original_name IS NULL) OR '
     '(resume_asset_id IS NOT NULL AND resume_original_name IS NOT NULL)))'),
    'INSERT INTO career_profile(id) VALUES(1)',
    ('CREATE TABLE career_experience(id TEXT PRIMARY KEY NOT NULL,'
     "kind TEXT NOT NULL CHECK(kind IN ('project','internship','custom')),"
     'section_label TEXT NOT NULL CHECK(length(section_label) BETWEEN 1 AND 40),'
     'title TEXT NOT NULL CHECK(length(title) BETWEEN 1 AND 200),'
     'organization TEXT NOT NULL CHECK(length(organization)<=200),role TEXT NOT NULL CHECK(length(role)<=200),'
     'period TEXT NOT NULL CHECK(length(period)<=100),content TEXT NOT NULL CHECK(length(content) BETWEEN 1 AND 20000),'
     'sort_order INTEGER NOT NULL,revision INTEGER NOT NULL CHECK(revision>=1),'
     'archived INTEGER NOT NULL CHECK(archived IN (0,1)),created_at TEXT NOT NULL,updated_at TEXT NOT NULL)'),
    'CREATE INDEX career_experience_order ON career_experience(archived,sort_order,id)',
    'CREATE INDEX resume_version_parent ON resume_version(parent_version_id,created_at)',
    *[(f'CREATE TRIGGER {table}_replace BEFORE INSERT ON {table} WHEN EXISTS(SELECT 1 FROM {table} WHERE id=NEW.id) '
       "BEGIN SELECT RAISE(ABORT,'Career identities cannot be replaced'); END")
      for table in ('resume_version','career_experience','career_profile')],
    *[(f'CREATE TRIGGER resume_version_{action.lower()} BEFORE {action} ON resume_version '
       "BEGIN SELECT RAISE(ABORT,'Confirmed experience versions are immutable'); END") for action in ('UPDATE','DELETE')],
    ('CREATE TRIGGER career_experience_identity BEFORE UPDATE ON career_experience WHEN '
     'NEW.id IS NOT OLD.id OR NEW.created_at IS NOT OLD.created_at '
     "BEGIN SELECT RAISE(ABORT,'Experience identity is stable'); END"),
    *[(f'CREATE TRIGGER {table}_delete BEFORE DELETE ON {table} '
       "BEGIN SELECT RAISE(ABORT,'Archive experience cards instead of deleting'); END")
      for table in ('career_experience','career_profile')],
    ('CREATE TRIGGER career_original_frozen BEFORE UPDATE OF resume_asset_id,resume_original_name ON career_profile '
     'WHEN OLD.resume_asset_id IS NOT NULL AND (NEW.resume_asset_id IS NOT OLD.resume_asset_id '
     'OR NEW.resume_original_name IS NOT OLD.resume_original_name) '
     "BEGIN SELECT RAISE(ABORT,'Original resume attachment is immutable'); END"),
    *[(f'CREATE TRIGGER {table}_asset_{operation.lower()} BEFORE {operation} ON {table} WHEN NEW.{column} IS NOT NULL '
       f"AND NOT EXISTS(SELECT 1 FROM plugin_asset WHERE id=NEW.{column} AND plugin_id='career' AND kind='resume') "
       "BEGIN SELECT RAISE(ABORT,'Career asset is not registered'); END")
      for table,column,operation in (('career_profile','resume_asset_id','INSERT'),
                                     ('career_profile','resume_asset_id','UPDATE'),('resume_version','asset_id','INSERT'))],
]


MIGRATION_26 = [
    ('CREATE TABLE career_jd_version(id TEXT PRIMARY KEY NOT NULL,'
     'parent_version_id TEXT REFERENCES career_jd_version(id),'
     'title TEXT NOT NULL CHECK(length(title) BETWEEN 1 AND 200),'
     'organization TEXT NOT NULL CHECK(length(organization)<=200),'
     'source_url TEXT NOT NULL CHECK(length(source_url)<=2000),'
     'body_text TEXT NOT NULL CHECK(length(body_text) BETWEEN 1 AND 30000),created_at TEXT NOT NULL,'
     'CHECK(parent_version_id IS NULL OR parent_version_id!=id))'),
    'ALTER TABLE career_profile ADD COLUMN current_jd_version_id TEXT REFERENCES career_jd_version(id)',
    ('CREATE TABLE career_claim(id TEXT PRIMARY KEY NOT NULL,resume_version_id TEXT NOT NULL REFERENCES resume_version(id),'
     "origin TEXT NOT NULL CHECK(origin IN ('confirmed_text','manual_addendum')),"
     'title TEXT NOT NULL CHECK(length(title) BETWEEN 1 AND 200),'
     'claim_text TEXT NOT NULL CHECK(length(claim_text) BETWEEN 1 AND 20000),'
     "source_span_json TEXT CHECK(source_span_json IS NULL OR (json_valid(source_span_json) AND json_type(source_span_json)='object' AND length(source_span_json)<=120000)),"
     'contribution TEXT NOT NULL CHECK(length(contribution)<=4000),'
     'metric_definition TEXT NOT NULL CHECK(length(metric_definition)<=4000),'
     "evidence_state TEXT NOT NULL CHECK(evidence_state IN ('needs_evidence','material_provided','user_confirmed')),"
     'missing_items TEXT NOT NULL CHECK(length(missing_items)<=4000),'
     'revision INTEGER NOT NULL CHECK(revision>=1),archived INTEGER NOT NULL CHECK(archived IN (0,1)),'
     'created_at TEXT NOT NULL,updated_at TEXT NOT NULL,'
     "CHECK((origin='confirmed_text' AND source_span_json IS NOT NULL) OR (origin='manual_addendum' AND source_span_json IS NULL)))"),
    ('CREATE TABLE career_claim_evidence(id TEXT PRIMARY KEY NOT NULL,claim_id TEXT NOT NULL REFERENCES career_claim(id),'
     "kind TEXT NOT NULL CHECK(kind IN ('implementation','experiment','test','document','demo','explanation')),"
     'title TEXT NOT NULL CHECK(length(title) BETWEEN 1 AND 200),'
     'excerpt TEXT NOT NULL CHECK(length(excerpt) BETWEEN 1 AND 12000),'
     'locator TEXT NOT NULL CHECK(length(locator)<=1000),url TEXT NOT NULL CHECK(length(url)<=2000),'
     'commit_hash TEXT NOT NULL CHECK(length(commit_hash)<=64),'
     'limitations TEXT NOT NULL CHECK(length(limitations)<=4000),'
     'replaces_id TEXT REFERENCES career_claim_evidence(id),'
     'archived INTEGER NOT NULL CHECK(archived IN (0,1)),created_at TEXT NOT NULL,'
     'CHECK(replaces_id IS NULL OR replaces_id!=id))'),
    'CREATE INDEX career_claim_resume ON career_claim(resume_version_id,archived,created_at,id)',
    'CREATE INDEX career_evidence_claim ON career_claim_evidence(claim_id,archived,created_at,id)',
    'CREATE INDEX career_evidence_replaces ON career_claim_evidence(replaces_id)',
    'CREATE INDEX career_jd_parent ON career_jd_version(parent_version_id,created_at)',
    *[(f'CREATE TRIGGER {table}_replace BEFORE INSERT ON {table} WHEN EXISTS(SELECT 1 FROM {table} WHERE id=NEW.id) '
       "BEGIN SELECT RAISE(ABORT,'Career identities cannot be replaced'); END")
      for table in ('career_claim','career_claim_evidence','career_jd_version')],
    *[(f'CREATE TRIGGER career_jd_{action.lower()} BEFORE {action} ON career_jd_version '
       "BEGIN SELECT RAISE(ABORT,'JD versions are immutable'); END") for action in ('UPDATE','DELETE')],
    *[(f'CREATE TRIGGER {table}_delete BEFORE DELETE ON {table} '
       "BEGIN SELECT RAISE(ABORT,'Archive career evidence instead of deleting'); END")
      for table in ('career_claim','career_claim_evidence')],
    ('CREATE TRIGGER career_claim_identity BEFORE UPDATE ON career_claim WHEN '
     'NEW.id IS NOT OLD.id OR NEW.resume_version_id IS NOT OLD.resume_version_id OR NEW.created_at IS NOT OLD.created_at '
     "BEGIN SELECT RAISE(ABORT,'Claim identity and frozen version are stable'); END"),
    ('CREATE TRIGGER career_evidence_immutable BEFORE UPDATE ON career_claim_evidence WHEN '
     'NEW.id IS NOT OLD.id OR NEW.claim_id IS NOT OLD.claim_id OR NEW.kind IS NOT OLD.kind OR '
     'NEW.title IS NOT OLD.title OR NEW.excerpt IS NOT OLD.excerpt OR NEW.locator IS NOT OLD.locator OR '
     'NEW.url IS NOT OLD.url OR NEW.commit_hash IS NOT OLD.commit_hash OR NEW.limitations IS NOT OLD.limitations OR '
     'NEW.replaces_id IS NOT OLD.replaces_id OR NEW.created_at IS NOT OLD.created_at '
     "BEGIN SELECT RAISE(ABORT,'Evidence content is immutable; create a replacement'); END"),
    ('CREATE TRIGGER career_evidence_replacement BEFORE INSERT ON career_claim_evidence WHEN NEW.replaces_id IS NOT NULL '
     'AND NOT EXISTS(SELECT 1 FROM career_claim_evidence WHERE id=NEW.replaces_id AND claim_id=NEW.claim_id) '
     "BEGIN SELECT RAISE(ABORT,'Replacement must belong to the same claim'); END"),
]


MIGRATION_27 = [
    """CREATE TABLE career_interview_session (
        id TEXT PRIMARY KEY, resume_version_id TEXT NOT NULL REFERENCES resume_version(id),
        jd_version_id TEXT REFERENCES career_jd_version(id),
        context_json TEXT NOT NULL CHECK(json_valid(context_json) AND length(context_json)<=120000),
        context_hash TEXT NOT NULL CHECK(length(context_hash)=64),
        status TEXT NOT NULL CHECK(status IN ('preparing','active','ended')),
        revision INTEGER NOT NULL CHECK(revision>=0),
        opening_job_id TEXT NOT NULL UNIQUE REFERENCES model_job(id),
        created_at TEXT NOT NULL, ended_at TEXT,
        CHECK((status='ended')=(ended_at IS NOT NULL)))""",
    """CREATE TABLE career_interview_turn (
        id TEXT PRIMARY KEY, session_id TEXT NOT NULL REFERENCES career_interview_session(id),
        ordinal INTEGER NOT NULL CHECK(ordinal>=1), role TEXT NOT NULL CHECK(role IN ('assistant','user')),
        content TEXT NOT NULL CHECK(length(trim(content))>=1 AND length(content)<=20000),
        question_json TEXT CHECK(question_json IS NULL OR (json_valid(question_json) AND length(question_json)<=120000)),
        reply_to_turn_id TEXT REFERENCES career_interview_turn(id),
        model_job_id TEXT UNIQUE REFERENCES model_job(id), created_at TEXT NOT NULL,
        UNIQUE(session_id,ordinal), UNIQUE(reply_to_turn_id),
        CHECK((role='assistant' AND length(content)<=1000 AND question_json IS NOT NULL AND model_job_id IS NOT NULL)
           OR (role='user' AND question_json IS NULL AND model_job_id IS NULL AND reply_to_turn_id IS NOT NULL)))""",
    "CREATE INDEX career_interview_recent ON career_interview_session(created_at,id)",
    """CREATE TRIGGER career_session_identity BEFORE UPDATE ON career_interview_session WHEN
        NEW.id IS NOT OLD.id OR NEW.resume_version_id IS NOT OLD.resume_version_id OR
        NEW.jd_version_id IS NOT OLD.jd_version_id OR NEW.context_json IS NOT OLD.context_json OR
        NEW.context_hash IS NOT OLD.context_hash OR NEW.opening_job_id IS NOT OLD.opening_job_id OR
        NEW.created_at IS NOT OLD.created_at OR NEW.revision!=OLD.revision+1 OR OLD.status='ended' OR
        NEW.revision!=(SELECT count(*) FROM career_interview_turn WHERE session_id=OLD.id)+(NEW.status='ended') OR
        NEW.status='preparing' OR (NEW.status='active' AND NEW.revision=0)
        BEGIN SELECT RAISE(ABORT,'Interview snapshot is immutable'); END""",
    "CREATE TRIGGER career_session_job_identity BEFORE INSERT ON career_interview_session WHEN EXISTS(SELECT 1 FROM career_interview_session WHERE opening_job_id=NEW.opening_job_id) BEGIN SELECT RAISE(ABORT,'Opening job belongs to its original session'); END",
    "CREATE TRIGGER career_session_initial BEFORE INSERT ON career_interview_session WHEN NEW.status!='preparing' OR NEW.revision!=0 OR NEW.ended_at IS NOT NULL BEGIN SELECT RAISE(ABORT,'Interview must start preparing'); END",
    """CREATE TRIGGER career_turn_sequence BEFORE INSERT ON career_interview_turn WHEN
        NOT EXISTS(SELECT 1 FROM career_interview_session WHERE id=NEW.session_id AND status!='ended') OR
        NEW.ordinal!=(SELECT count(*)+1 FROM career_interview_turn WHERE session_id=NEW.session_id) OR
        (NEW.ordinal=1 AND (NEW.role!='assistant' OR NEW.reply_to_turn_id IS NOT NULL)) OR
        (NEW.ordinal>1 AND NOT EXISTS(SELECT 1 FROM career_interview_turn WHERE
            session_id=NEW.session_id AND ordinal=NEW.ordinal-1 AND id=NEW.reply_to_turn_id AND role!=NEW.role))
        BEGIN SELECT RAISE(ABORT,'Interview turn must append to its current opposite-role turn'); END""",
    "CREATE TRIGGER career_turn_immutable BEFORE UPDATE ON career_interview_turn BEGIN SELECT RAISE(ABORT,'Interview turns are immutable'); END",
]
for _table in ('career_interview_session','career_interview_turn'):
    MIGRATION_27 += [
        f"CREATE TRIGGER {_table}_stable BEFORE INSERT ON {_table} WHEN EXISTS(SELECT 1 FROM {_table} WHERE id=NEW.id) BEGIN SELECT RAISE(ABORT,'Stable interview identity'); END",
        f"CREATE TRIGGER {_table}_retain BEFORE DELETE ON {_table} BEGIN SELECT RAISE(ABORT,'Interview history is retained'); END",
    ]


MIGRATION_28 = [
    """CREATE TABLE career_interview_feedback (
        id TEXT PRIMARY KEY, session_id TEXT NOT NULL REFERENCES career_interview_session(id),
        conversation_revision INTEGER NOT NULL CHECK(conversation_revision>=2),
        model_job_id TEXT NOT NULL UNIQUE REFERENCES model_job(id),
        payload_json TEXT NOT NULL CHECK(json_valid(payload_json) AND length(payload_json)<=120000),
        created_at TEXT NOT NULL)""",
    "CREATE INDEX career_feedback_session ON career_interview_feedback(session_id,created_at,id)",
    "CREATE TRIGGER career_feedback_immutable BEFORE UPDATE ON career_interview_feedback BEGIN SELECT RAISE(ABORT,'Feedback is immutable'); END",
    "CREATE TRIGGER career_feedback_retain BEFORE DELETE ON career_interview_feedback BEGIN SELECT RAISE(ABORT,'Feedback is retained'); END",
    "CREATE TRIGGER career_feedback_stable BEFORE INSERT ON career_interview_feedback WHEN EXISTS(SELECT 1 FROM career_interview_feedback WHERE id=NEW.id OR model_job_id=NEW.model_job_id) BEGIN SELECT RAISE(ABORT,'Stable feedback identity'); END",
]


MIGRATION_29 = [
    """CREATE TABLE career_knowledge_link (
        id TEXT PRIMARY KEY,
        claim_id TEXT REFERENCES career_claim(id),
        feedback_id TEXT REFERENCES career_interview_feedback(id),
        observation_index INTEGER,
        source_key TEXT NOT NULL, source_title TEXT NOT NULL CHECK(length(source_title)<=500),
        source_revision INTEGER NOT NULL CHECK(source_revision>=1),
        source_session_id TEXT REFERENCES career_interview_session(id),
        source_resume_version_id TEXT REFERENCES resume_version(id), source_created_at TEXT NOT NULL,
        topic_id TEXT REFERENCES wiki_topic(id), question_id TEXT REFERENCES question(id),
        target_key TEXT NOT NULL, target_title TEXT NOT NULL CHECK(length(target_title)<=20000),
        target_version TEXT NOT NULL,
        revision INTEGER NOT NULL CHECK(revision>=1), archived INTEGER NOT NULL CHECK(archived IN (0,1)),
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
        UNIQUE(source_key,target_key),
        CHECK((claim_id IS NOT NULL AND feedback_id IS NULL AND observation_index IS NULL AND source_session_id IS NULL AND source_resume_version_id IS NOT NULL AND source_key='claim:'||claim_id)
           OR (claim_id IS NULL AND feedback_id IS NOT NULL AND observation_index IS NOT NULL AND observation_index>=0 AND observation_index<6 AND source_session_id IS NOT NULL AND source_resume_version_id IS NULL AND source_key='feedback:'||feedback_id||':'||observation_index)),
        CHECK((topic_id IS NOT NULL AND question_id IS NULL AND target_key='topic:'||topic_id)
           OR (topic_id IS NULL AND question_id IS NOT NULL AND target_key='question:'||question_id)))""",
    "CREATE INDEX career_link_topic ON career_knowledge_link(topic_id,archived)",
    "CREATE INDEX career_link_question ON career_knowledge_link(question_id,archived)",
    "CREATE INDEX career_link_feedback ON career_knowledge_link(feedback_id,archived)",
    "CREATE TRIGGER career_link_retain BEFORE DELETE ON career_knowledge_link BEGIN SELECT RAISE(ABORT,'Knowledge links are retained'); END",
    "CREATE TRIGGER career_link_stable BEFORE INSERT ON career_knowledge_link WHEN EXISTS(SELECT 1 FROM career_knowledge_link WHERE id=NEW.id OR (source_key=NEW.source_key AND target_key=NEW.target_key)) BEGIN SELECT RAISE(ABORT,'Stable knowledge link identity'); END",
    """CREATE TRIGGER career_link_identity BEFORE UPDATE ON career_knowledge_link
        WHEN NEW.id IS NOT OLD.id OR NEW.claim_id IS NOT OLD.claim_id OR NEW.feedback_id IS NOT OLD.feedback_id
          OR NEW.observation_index IS NOT OLD.observation_index OR NEW.source_key IS NOT OLD.source_key
          OR NEW.source_title IS NOT OLD.source_title OR NEW.source_revision IS NOT OLD.source_revision
          OR NEW.source_session_id IS NOT OLD.source_session_id OR NEW.source_resume_version_id IS NOT OLD.source_resume_version_id
          OR NEW.source_created_at IS NOT OLD.source_created_at OR NEW.topic_id IS NOT OLD.topic_id
          OR NEW.question_id IS NOT OLD.question_id OR NEW.target_key IS NOT OLD.target_key
          OR NEW.target_title IS NOT OLD.target_title OR NEW.target_version IS NOT OLD.target_version
          OR NEW.created_at IS NOT OLD.created_at OR NEW.revision!=OLD.revision+1
        BEGIN SELECT RAISE(ABORT,'Knowledge link identity is immutable'); END""",
]


MIGRATION_30 = [
    ("CREATE TABLE mastery_assessment_v30(id TEXT PRIMARY KEY,question_id TEXT NOT NULL REFERENCES question(id),"
     "review_basis_id TEXT NOT NULL REFERENCES review_basis(id),attempt_id TEXT REFERENCES attempt(id),"
     "level TEXT NOT NULL CHECK(level IN ('unknown','vague','partial','proficient')),request_key TEXT NOT NULL UNIQUE,"
     "created_at TEXT NOT NULL)"),
    ("INSERT INTO mastery_assessment_v30(rowid,id,question_id,review_basis_id,attempt_id,level,request_key,created_at) "
     "SELECT rowid,id,question_id,review_basis_id,attempt_id,level,request_key,created_at FROM mastery_assessment"),
    "DROP TABLE mastery_assessment",
    "ALTER TABLE mastery_assessment_v30 RENAME TO mastery_assessment",
    "CREATE INDEX mastery_assessment_current ON mastery_assessment(question_id,review_basis_id,created_at)",
    "CREATE INDEX mastery_assessment_attempt ON mastery_assessment(attempt_id)",
]


MIGRATION_31 = [
    """CREATE TABLE review_schedule_policy (
        review_round_id TEXT PRIMARY KEY REFERENCES review_round(id),
        algorithm TEXT NOT NULL CHECK(algorithm='fsrs-6.3.2'),
        activated_at TEXT NOT NULL,
        scheduler_json TEXT NOT NULL CHECK(json_valid(scheduler_json)),
        seed_card_json TEXT NOT NULL CHECK(json_valid(seed_card_json)),
        policy_json TEXT NOT NULL CHECK(json_valid(policy_json)))""",
    "CREATE TRIGGER review_policy_immutable BEFORE UPDATE ON review_schedule_policy BEGIN SELECT RAISE(ABORT,'Review policy is frozen'); END",
    "CREATE TRIGGER review_policy_retain BEFORE DELETE ON review_schedule_policy BEGIN SELECT RAISE(ABORT,'Review policy is retained'); END",
    "CREATE TRIGGER review_policy_stable BEFORE INSERT ON review_schedule_policy WHEN EXISTS(SELECT 1 FROM review_schedule_policy WHERE review_round_id=NEW.review_round_id) BEGIN SELECT RAISE(ABORT,'Stable review policy identity'); END",
]


MIGRATION_32 = [
    "CREATE TABLE checkin_reminder (id INTEGER PRIMARY KEY CHECK(id=1), reminder_time TEXT NOT NULL, revision INTEGER NOT NULL CHECK(revision>0), updated_at TEXT NOT NULL)",
    """CREATE TABLE daily_checkin (
        id TEXT PRIMARY KEY, activity_date TEXT NOT NULL,
        exercise INTEGER NOT NULL CHECK(typeof(exercise)='integer' AND exercise BETWEEN 0 AND 10),
        study INTEGER NOT NULL CHECK(typeof(study)='integer' AND study BETWEEN 0 AND 10),
        life INTEGER NOT NULL CHECK(typeof(life)='integer' AND life BETWEEN 0 AND 10),
        enjoyment INTEGER NOT NULL CHECK(typeof(enjoyment)='integer' AND enjoyment BETWEEN 0 AND 10),
        note TEXT NOT NULL CHECK(length(note)<=4000),
        revision INTEGER NOT NULL CHECK(revision>0), saved_at TEXT NOT NULL,
        UNIQUE(activity_date,revision))""",
    "CREATE TRIGGER checkin_immutable BEFORE UPDATE ON daily_checkin BEGIN SELECT RAISE(ABORT,'Check-in history is retained'); END",
    "CREATE TRIGGER checkin_retain BEFORE DELETE ON daily_checkin BEGIN SELECT RAISE(ABORT,'Check-in history is retained'); END",
    "CREATE TRIGGER checkin_stable BEFORE INSERT ON daily_checkin WHEN EXISTS(SELECT 1 FROM daily_checkin WHERE id=NEW.id) BEGIN SELECT RAISE(ABORT,'Stable check-in identity'); END",
]


def migrate(connection, backup=True):
    version = connection.execute("SELECT COALESCE(MAX(version),0) FROM schema_version").fetchone()[0]
    if version > CURRENT_VERSION:
        raise RuntimeError("database schema is newer than this application")
    if version >= CURRENT_VERSION:
        return
    location = connection.execute("PRAGMA database_list").fetchone()[2]
    if location and backup:
        backup_path = Path(location).with_name(f"pre-migration-v{version}-{datetime.now(UTC):%Y%m%d%H%M%S%f}.db")
        with closing(sqlite3.connect(backup_path)) as destination:
            connection.backup(destination)
    with transaction(connection):
        for target, statements in ((2, MIGRATION_2), (3, MIGRATION_3), (4, MIGRATION_4), (5, MIGRATION_5), (6, MIGRATION_6), (7, MIGRATION_7), (8, MIGRATION_8), (9, MIGRATION_9), (10, MIGRATION_10), (11, MIGRATION_11), (12, MIGRATION_12), (13, MIGRATION_13), (14, MIGRATION_14), (15, MIGRATION_15), (16, MIGRATION_16), (17, MIGRATION_17), (18, MIGRATION_18), (19, MIGRATION_19), (20, []), (21, []), (22, MIGRATION_22), (23, MIGRATION_23), (24, MIGRATION_24), (25, MIGRATION_25), (26, MIGRATION_26), (27, MIGRATION_27), (28, MIGRATION_28), (29, MIGRATION_29), (30, MIGRATION_30), (31, MIGRATION_31), (32, MIGRATION_32), (33, MIGRATION_33)):
            if version < target <= CURRENT_VERSION:
                for statement in statements:
                    connection.execute(statement)
                if target == 12:
                    _retract_unverified_model_scores(connection)
                if target == 19:
                    from app.core.ownership import register_existing_ownership
                    register_existing_ownership(connection)
                if target == 20:
                    from app.core.ownership import register_source_ownership
                    register_source_ownership(connection)
                if target == 21:
                    from app.core.ownership import register_entry_ownership
                    register_entry_ownership(connection)
                if target == 22:
                    from app.core.ownership import register_model_ownership
                    register_model_ownership(connection)
                if target == 23:
                    from app.core.ownership import register_source_display_ownership
                    register_source_display_ownership(connection)
                if target == 24:
                    from app.core.ownership import register_wiki_ownership
                    register_wiki_ownership(connection)
                if target == 25:
                    from app.core.ownership import register_career_profile_ownership
                    register_career_profile_ownership(connection)
                if target == 26:
                    from app.core.ownership import register_career_dossier_ownership
                    register_career_dossier_ownership(connection)
                if target == 27:
                    from app.core.ownership import register_career_interview_ownership
                    register_career_interview_ownership(connection)
                if target == 28:
                    from app.core.ownership import register_career_feedback_ownership
                    register_career_feedback_ownership(connection)
                if target == 29:
                    from app.core.ownership import register_career_wiki_ownership
                    register_career_wiki_ownership(connection)
                if target == 32:
                    from app.core.ownership import register_checkin_ownership
                    register_checkin_ownership(connection)
                if target == 31:
                    from app.core.ownership import register_review_schedule_ownership
                    from app.learning.review_schedule import initialize_existing_policies
                    register_review_schedule_ownership(connection)
                    initialize_existing_policies(connection, datetime.now(UTC))
                if target == 33:
                    from app.core.ownership import register_theory_design_ownership
                    register_theory_design_ownership(connection)
                connection.execute("INSERT INTO schema_version VALUES (?,?)", (target, datetime.now(UTC).isoformat()))


def _retract_unverified_model_scores(connection):
    """Retain audit rows but withdraw legacy automatic scores lacking verification."""
    rows = connection.execute("SELECT e.id,a.id AS attempt_id,a.review_round_id,a.activity_date FROM evaluation e "
        "JOIN attempt a ON a.id=e.attempt_id JOIN question_version v ON v.id=a.question_version_id "
        "JOIN question q ON q.id=v.question_id LEFT JOIN reference_verification r ON r.version_id=v.id "
        "WHERE q.source_kind='derived' AND COALESCE(r.verified,0)=0 AND e.corrected_by_user=0 "
        "AND e.adopted=1 AND e.verdict!='unable_to_assess'").fetchall()
    for row in rows:
        connection.execute('UPDATE evaluation SET adopted=0 WHERE id=?', (row['id'],))
        connection.execute("UPDATE reflection SET stale=1 WHERE activity_date=? AND author='model'", (row['activity_date'],))
        from app.learning.review import record_valid_pass
        record_valid_pass(connection, row['attempt_id'], False, include_guided=False)
