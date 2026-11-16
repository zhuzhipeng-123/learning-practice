"""Published ownership baseline for migration 19 and current schema verification."""

TABLES_V18 = frozenset({
    'alignment_request', 'alignment_request_run', 'alignment_run', 'answer_exposure', 'attempt',
    'candidate_resolution', 'category', 'daily_plan', 'evaluation', 'evaluation_job_target',
    'free_practice_batch', 'idempotency_record', 'interview_derivation', 'interview_session',
    'interview_setup', 'interview_turn', 'llm_module_settings', 'mastery_assessment', 'model_job',
    'model_job_execution', 'model_request', 'parser_candidate', 'provider_cooldown', 'question',
    'question_derivation', 'question_exposure', 'question_version', 'reference_correction',
    'reference_correction_history', 'reference_verification', 'reflection', 'review_basis',
    'review_event', 'review_round', 'schema_version', 'source', 'source_binding', 'source_dependency',
    'source_provenance', 'source_snapshot', 'source_sync_state', 'source_tree_member', 'sync_run',
    'task', 'valid_review_pass', 'version_resources',
})
TABLES_V19 = TABLES_V18 | {'plugin_registry', 'plugin_asset'}
LEARNING_TABLES_V19 = frozenset({
    'answer_exposure', 'attempt', 'category', 'daily_plan', 'evaluation', 'interview_derivation',
    'interview_session', 'interview_turn', 'mastery_assessment', 'question', 'question_derivation',
    'question_exposure', 'question_version', 'reference_correction', 'reference_correction_history',
    'reference_verification', 'reflection', 'review_basis', 'review_event', 'review_round', 'source',
    'source_binding', 'source_dependency', 'source_provenance', 'source_snapshot', 'source_sync_state',
    'source_tree_member', 'task', 'valid_review_pass', 'version_resources',
})
WIKI_TABLES = frozenset({'wiki_topic', 'wiki_topic_revision', 'wiki_topic_question',
                         'wiki_topic_relation', 'wiki_topic_citation', 'wiki_topic_event'})
CAREER_PROFILE_TABLES = frozenset({'career_profile','resume_version','career_experience'})
CAREER_DOSSIER_TABLES = frozenset({'career_claim','career_claim_evidence','career_jd_version'})
CAREER_INTERVIEW_TABLES = frozenset({'career_interview_session','career_interview_turn','career_interview_feedback'})
CAREER_WIKI_TABLES = frozenset({'career_knowledge_link'})
THEORY_DESIGN_TABLES_V33 = frozenset({'theory_task_design', 'theory_attempt_state'})
CURRENT_REQUIRED_TABLES = THEORY_DESIGN_TABLES_V33 | TABLES_V19 | {'source_display', 'review_schedule_policy', 'daily_checkin', 'checkin_reminder'} | WIKI_TABLES | CAREER_PROFILE_TABLES | CAREER_DOSSIER_TABLES | CAREER_INTERVIEW_TABLES | CAREER_WIKI_TABLES

SOURCES_TABLES_V20 = frozenset({
    'source', 'source_binding', 'source_dependency', 'source_provenance', 'source_snapshot',
    'source_sync_state', 'source_tree_member', 'alignment_request', 'alignment_request_run',
    'alignment_run', 'parser_candidate', 'candidate_resolution', 'sync_run',
})
