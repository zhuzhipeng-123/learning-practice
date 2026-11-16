"""Reveal one part's requested help after recording parent-level exposure."""
import json

from app.learning.practice import expose_answer
from app.learning.theory_design_progress import load_guided_attempt
from app.storage.transactions import atomic


@atomic
def reveal_design_help(connection, task_id, design_id, part_key, kind, at):
    row = load_guided_attempt(connection, task_id, design_id)
    design = connection.execute('SELECT private_json FROM theory_task_design WHERE id=?', (design_id,)).fetchone()
    public_keys = {part['key'] for part in json.loads(row['public_json'])['parts']}
    if part_key not in public_keys:
        raise LookupError('这个小问不属于当前作答')
    part = next((part for part in json.loads(design['private_json'])['parts'] if part['key'] == part_key), None)
    if not part or not part.get(kind):
        raise LookupError('这个小问没有所选帮助')
    exposed = kind != 'clarification' or part.get('clarification_safe') is not True
    if exposed:
        expose_answer(connection, task_id, at, attempt_id=row['attempt_id'])
    returned_kind = 'hint' if kind == 'clarification' and exposed else kind
    return {'part_key': part_key, 'kind': returned_kind, 'text': part[kind], 'answer_exposed': exposed}
