"""Shared free-practice steps; callers retain validation and response contracts."""

from dataclasses import asdict

from app.core.model_budget import ORIGINAL_LIMIT, VARIANT_LIMIT
from app.core.plugin_runtime import require_plugin, runtime_token
from app.plugins.free_practice.free_practice import add_free_practice
from app.plugins.free_practice.practice_generation import generate_variants
from app.plugins.free_practice.practice_selection import select_by_description


def validate_spec(spec):
    if spec.get('question_type') not in {'code', 'theory'}:
        raise ValueError('请选择代码或八股')
    if spec.get('question_source') not in {'original', 'variant'} or spec.get('mode') not in {'random', 'topic'}:
        raise ValueError('请选择有效的题目来源和练习方式')
    maximum = VARIANT_LIMIT if spec['question_source'] == 'variant' else ORIGINAL_LIMIT
    if type(spec.get('count')) is not int or not 1 <= spec['count'] <= maximum:
        raise ValueError(f'本次题数请填写 1 至 {maximum}')
    if not isinstance(spec.get('theme'), str) or len(spec['theme']) > 2000:
        raise ValueError('练习范围不能超过 2000 字')
    if spec['mode'] == 'topic' and not spec['theme'].strip():
        raise ValueError('请描述想练的内容，或选择完全随机')


def execute_free_request(connection, spec, request_key, *, owner_token=None):
    if owner_token is None:
        owner_token = runtime_token(connection)
    require_plugin(connection, 'free_practice', expected_token=owner_token)
    selected = select_free_request(connection, spec, request_key, owner_token=owner_token)
    result = allocate_free_request(connection, spec['plan_id'], spec, request_key, selected,
                                   owner_token=owner_token)
    return asdict(result) if spec['question_source'] == 'original' else result


def select_free_request(connection, spec, request_key, *, owner_token):
    only_new = True if spec['question_source'] == 'original' else spec['only_new']
    return select_by_description(connection, spec['theme'], spec['count'], request_key, only_new,
                                 question_type=spec['question_type'], owner_token=owner_token) if spec['mode'] == 'topic' else None


def allocate_free_request(connection, plan_id, spec, request_key, selected, *, owner_token):
    theme = spec['theme'] if spec['mode'] == 'topic' else ''
    if spec['question_source'] == 'original':
        return add_free_practice(connection, plan_id, theme, spec['count'], request_key,
                                 source_checked=False, used_cache=True, selected_ids=selected,
                                 only_new=True, question_type=spec['question_type'], owner_token=owner_token)
    return generate_variants(connection, plan_id, theme, spec['count'], spec['question_type'],
                             spec['only_new'], request_key, selected, owner_token=owner_token)


def free_cards(connection, task_ids):
    from app.learning.theory_design_state import card_designs

    cards = []
    for task_id in task_ids:
        row = connection.execute(
            'SELECT t.id,t.status,t.cancelled_at,v.prompt,v.category_path,q.question_type,EXISTS '
            '(SELECT 1 FROM question_derivation d WHERE d.question_id=q.id) is_variant, '
            "(SELECT s.id FROM interview_session s WHERE s.task_id=t.id AND (s.status='active' OR t.status='completed') "
            "AND (t.status='completed' OR NOT EXISTS(SELECT 1 FROM attempt a WHERE a.task_id=t.id AND a.submitted_at IS NULL)) "
            'ORDER BY s.rowid DESC LIMIT 1) session_id, '
            'EXISTS(SELECT 1 FROM reference_correction c WHERE c.version_id=t.question_version_id) has_correction FROM task t '
            'JOIN question_version v ON v.id=t.question_version_id JOIN question q ON q.id=t.question_id '
            'WHERE t.id=?', (task_id,),
        ).fetchone()
        if row:
            cards.append(dict(row))
    designs = card_designs(connection, cards)
    for card in cards:
        if card['id'] in designs:
            card['design'] = designs[card['id']]
    return cards
