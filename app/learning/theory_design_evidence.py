"""Read finalized guided answers without exposing private model material."""
import json

from app.learning.theory_design_answers import validate_progress
from app.learning.theory_design_contract import FORMAT_VERSION, design_output_hash

GUIDED_RUBRIC = 'theory-design-v1'


def guided_evidence(connection, attempt_ids):
    """Return validated snapshots keyed by attempt ID; invalid guided data remains marked."""
    ids = list(attempt_ids)
    if not ids:
        return {}
    return {row['attempt_id']: _snapshot(row) for row in connection.execute(
        'SELECT s.*,d.task_id,d.question_version_id,d.public_json,d.private_json,d.coverage_status,'
        'd.output_hash published_hash,a.task_id attempt_task,a.question_version_id attempt_version '
        'FROM theory_attempt_state s JOIN attempt a ON a.id=s.attempt_id '
        'LEFT JOIN theory_task_design d ON d.id=s.design_id WHERE s.presentation=\'guided\' '
        'AND a.submitted_at IS NOT NULL AND a.id IN (SELECT value FROM json_each(?))', (json.dumps(ids),))}


def _snapshot(row):
    if (not row['finalized_at'] or row['task_id'] != row['attempt_task']
            or row['question_version_id'] != row['attempt_version'] or row['output_hash'] != row['published_hash']):
        return None
    try:
        public = json.loads(row['public_json'])
        private = json.loads(row['private_json'])
        coverage = row['coverage_status']
        if (public['format_version'] != FORMAT_VERSION
                or design_output_hash(public, private, coverage) != row['output_hash']):
            return None
        questions = public['parts']
        keys = [part['key'] for part in questions]
        if len(set(keys)) != len(keys):
            return None
        progress, _ = validate_progress({'answers': json.loads(row['answers_json']), 'note': row['draft_note'] or ''},
                                        keys, final=True)
        parts = [{**answer.model_dump(), 'question': question['question']}
                 for question, answer in zip(questions, progress.answers, strict=True)]
        return {'format_version': FORMAT_VERSION, 'design_id': row['design_id'], 'output_hash': row['output_hash'],
                'question_version_id': row['question_version_id'], 'coverage_status': coverage,
                'submission_coverage': row['submission_coverage'], 'shared_context': public['shared_context'],
                'scope_note': public['scope_note'], 'parts': parts}
    except (KeyError, TypeError, ValueError):
        return None


def whole_answer(snapshot):
    return (snapshot['coverage_status'] == 'full' and snapshot['submission_coverage'] == 'full'
            and all(part['state'] == 'answered' for part in snapshot['parts']))


def guided_feedback(raw_json):
    if not raw_json:
        return None
    try:
        result = json.loads(raw_json)
    except (ValueError, TypeError):
        return None
    if isinstance(result, dict) and result.get('theory_design_format') == FORMAT_VERSION:
        return result
    return None
