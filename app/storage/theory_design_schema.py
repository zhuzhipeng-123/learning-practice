"""Schema 33 stores frozen theory wording and part progress beside the parent facts."""

MIGRATION_33 = [
    "CREATE UNIQUE INDEX task_design_version_key ON task(id,question_version_id)",
    """CREATE TABLE theory_task_design (
        id TEXT PRIMARY KEY NOT NULL,
        task_id TEXT NOT NULL UNIQUE,
        question_version_id TEXT NOT NULL,
        status TEXT NOT NULL CHECK(status IN (
            'queued','running','ready','insufficient','skipped','failed','interrupted','cancelled')),
        generation_job_id TEXT UNIQUE REFERENCES model_job(id),
        public_json TEXT CHECK(public_json IS NULL OR json_valid(public_json)),
        private_json TEXT CHECK(private_json IS NULL OR json_valid(private_json)),
        coverage_status TEXT NOT NULL DEFAULT 'unknown' CHECK(coverage_status IN ('full','partial','unknown')),
        quality_json TEXT NOT NULL DEFAULT '[]' CHECK(json_valid(quality_json)),
        output_hash TEXT,
        error_code TEXT,
        error_message TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        FOREIGN KEY(task_id,question_version_id) REFERENCES task(id,question_version_id),
        CHECK(
            (output_hash IS NULL AND public_json IS NULL AND private_json IS NULL
             AND coverage_status='unknown' AND status!='ready')
            OR (output_hash IS NOT NULL AND length(output_hash)=64
                AND output_hash NOT GLOB '*[^0-9a-f]*' AND public_json IS NOT NULL AND private_json IS NOT NULL
                AND coverage_status IN ('full','partial') AND generation_job_id IS NOT NULL)
        )
    )""",
    "CREATE INDEX theory_task_design_queue ON theory_task_design(status,created_at)",
    """CREATE TRIGGER theory_task_design_stable BEFORE INSERT ON theory_task_design
        WHEN EXISTS(SELECT 1 FROM theory_task_design WHERE id=NEW.id OR task_id=NEW.task_id
                   OR generation_job_id=NEW.generation_job_id)
        BEGIN SELECT RAISE(ABORT,'Theory design already exists'); END""",
    """CREATE TRIGGER theory_task_design_original BEFORE INSERT ON theory_task_design
        WHEN NOT EXISTS(SELECT 1 FROM task t JOIN question q ON q.id=t.question_id
                        WHERE t.id=NEW.task_id AND q.question_type='theory')
        BEGIN SELECT RAISE(ABORT,'Theory design requires a theory task'); END""",
    """CREATE TRIGGER theory_task_design_frozen BEFORE UPDATE ON theory_task_design
        WHEN NEW.id IS NOT OLD.id OR NEW.task_id IS NOT OLD.task_id
          OR NEW.question_version_id IS NOT OLD.question_version_id OR NEW.created_at IS NOT OLD.created_at
          OR (OLD.generation_job_id IS NOT NULL AND NEW.generation_job_id IS NOT OLD.generation_job_id)
          OR (OLD.output_hash IS NOT NULL AND (NEW.output_hash IS NOT OLD.output_hash
             OR NEW.public_json IS NOT OLD.public_json OR NEW.private_json IS NOT OLD.private_json
             OR NEW.coverage_status IS NOT OLD.coverage_status))
        BEGIN SELECT RAISE(ABORT,'Theory design identity and published content are frozen'); END""",
    """CREATE TRIGGER theory_task_design_retain BEFORE DELETE ON theory_task_design
        BEGIN SELECT RAISE(ABORT,'Theory designs are retained'); END""",
    """CREATE TABLE theory_attempt_state (
        attempt_id TEXT PRIMARY KEY NOT NULL REFERENCES attempt(id),
        design_id TEXT NOT NULL REFERENCES theory_task_design(id),
        presentation TEXT NOT NULL CHECK(presentation IN ('original','guided')),
        output_hash TEXT,
        answers_json TEXT NOT NULL DEFAULT '[]' CHECK(json_valid(answers_json)),
        draft_note TEXT CHECK(draft_note IS NULL OR length(draft_note)<=20000),
        revision INTEGER NOT NULL DEFAULT 1 CHECK(typeof(revision)='integer' AND revision>0),
        finalized_at TEXT,
        submission_coverage TEXT NOT NULL DEFAULT 'unknown' CHECK(submission_coverage IN ('full','partial','unknown')),
        submission_key TEXT UNIQUE,
        updated_at TEXT NOT NULL,
        CHECK((presentation='original' AND output_hash IS NULL)
              OR (presentation='guided' AND output_hash IS NOT NULL)),
        CHECK((finalized_at IS NULL AND submission_key IS NULL AND submission_coverage='unknown')
              OR (finalized_at IS NOT NULL AND submission_key IS NOT NULL AND presentation='guided'))
    )""",
    "CREATE INDEX theory_attempt_design ON theory_attempt_state(design_id)",
    """CREATE TRIGGER theory_attempt_state_binding BEFORE INSERT ON theory_attempt_state
        WHEN NOT EXISTS(
            SELECT 1 FROM attempt a JOIN theory_task_design d ON d.id=NEW.design_id
            WHERE a.id=NEW.attempt_id AND a.task_id=d.task_id AND a.question_version_id=d.question_version_id
              AND a.submitted_at IS NULL
              AND (NEW.presentation='original' OR (d.status='ready' AND NEW.output_hash=d.output_hash))
        )
        BEGIN SELECT RAISE(ABORT,'Theory attempt does not match its task or published design'); END""",
    """CREATE TRIGGER theory_attempt_state_stable BEFORE INSERT ON theory_attempt_state
        WHEN EXISTS(SELECT 1 FROM theory_attempt_state WHERE attempt_id=NEW.attempt_id
                   OR submission_key=NEW.submission_key)
        BEGIN SELECT RAISE(ABORT,'Theory attempt state already exists'); END""",
    """CREATE TRIGGER theory_attempt_state_frozen BEFORE UPDATE ON theory_attempt_state
        WHEN OLD.finalized_at IS NOT NULL OR NEW.attempt_id IS NOT OLD.attempt_id
          OR NEW.design_id IS NOT OLD.design_id OR NEW.presentation IS NOT OLD.presentation
          OR NEW.output_hash IS NOT OLD.output_hash OR NEW.revision!=OLD.revision+1
        BEGIN SELECT RAISE(ABORT,'Theory attempt identity and finalized answers are frozen'); END""",
    """CREATE TRIGGER theory_attempt_state_retain BEFORE DELETE ON theory_attempt_state
        BEGIN SELECT RAISE(ABORT,'Theory attempt state is retained'); END""",
    """CREATE TRIGGER theory_attempt_parent_frozen BEFORE UPDATE OF task_id,question_version_id ON attempt
        WHEN (NEW.task_id IS NOT OLD.task_id OR NEW.question_version_id IS NOT OLD.question_version_id)
          AND EXISTS(SELECT 1 FROM theory_attempt_state WHERE attempt_id=OLD.id)
        BEGIN SELECT RAISE(ABORT,'Theory attempt parent is frozen'); END""",
]
