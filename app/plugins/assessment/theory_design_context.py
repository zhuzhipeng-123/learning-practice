"""Use only the text and evidence frozen to this task's question version."""
import json

from app.learning.materials import material_closure
from app.learning.reference_corrections import get_correction
from app.learning.reference_state import verification
from app.learning.theory_design_contract import reference_excerpt_options
from app.learning.theory_design_guide import SCOPED_DESIGN_CONTEXT

TEXT_MATERIAL = {'text', 'code', 'ordered_content'}


class DesignSourceUnavailable(ValueError):
    """An expected source limitation leaves the parent available as written."""


def _text_resources(row):
    try:
        ids = json.loads(row['reference_ids_json'] or '[]')
        materials = json.loads(row['materials_json'] or '[]')
        if not isinstance(ids, list) or any(not isinstance(item, str) for item in ids):
            raise ValueError('invalid reference id list')
        if not isinstance(materials, list) or any(not isinstance(item, dict) for item in materials):
            raise ValueError('invalid material list')
        records = list(material_closure(materials))
        reference_media = set()
        reference_sheets = set()
        for item in records:
            kind = item.get('kind')
            if item.get('status') != 'complete':
                raise DesignSourceUnavailable('本题有需要读取的非文本素材或资料缺口，保留原题')
            if kind == 'media' and item.get('role') == 'reference' and all(
                isinstance(item.get(field), str) and item[field] for field in ('block_id', 'path', 'sha256')
            ):
                reference_media.add(item['block_id'])
            elif kind == 'sheet' and item.get('role') == 'reference':
                key, text = item.get('block_id'), item.get('text')
                if not (isinstance(key, str) and key and isinstance(text, str) and text.strip()
                        and text.strip() in row['reference_text']):
                    raise DesignSourceUnavailable('电子表格缺少可用的冻结文字，保留原题')
                reference_sheets.add(key)
            elif kind not in TEXT_MATERIAL:
                raise DesignSourceUnavailable('本题有需要读取的非文本素材或资料缺口，保留原题')
        for item in records:
            if item.get('kind') == 'ordered_content':
                nodes = item.get('nodes')
                if not isinstance(nodes, list) or any(not isinstance(node, dict) or
                    not ((node.get('kind') in {'text', 'code'} and isinstance(node.get('text'), str))
                         or (node.get('kind') == 'media' and item.get('role') == 'reference'
                             and node.get('block_id') in reference_media)
                         or (node.get('kind') == 'sheet' and item.get('role') == 'reference'
                             and node.get('block_id') in reference_sheets))
                    for node in nodes):
                    raise DesignSourceUnavailable('本题的内容顺序包含非文本素材或资料缺口，保留原题')
    except DesignSourceUnavailable:
        raise
    except (TypeError, ValueError) as error:
        raise DesignSourceUnavailable('本题的冻结素材格式不可用，保留原题') from error
    return [key for key in ids if key not in reference_media], bool(reference_media)


def frozen_design_context(connection, task_id, design_id):
    row = connection.execute(
        'SELECT t.question_version_id, q.question_type, q.source_kind, v.prompt, v.category_path, '
        'v.reference_text, v.material_status, r.reference_ids_json, r.materials_json '
        'FROM task t JOIN question q ON q.id=t.question_id '
        'JOIN question_version v ON v.id=t.question_version_id AND v.question_id=q.id '
        'LEFT JOIN version_resources r ON r.version_id=v.id WHERE t.id=?',
        (task_id,),
    ).fetchone()
    if row is None or row['question_type'] != 'theory' or row['source_kind'] != 'feishu':
        raise DesignSourceUnavailable('题意整理仅用于已选的八股原题')
    version = row['question_version_id']
    if row['material_status'] not in {'complete', 'verified', 'text_complete'} or not (
        row['reference_text'] and row['reference_text'].strip() and verification(connection, version)['verified']
    ):
        raise DesignSourceUnavailable('本题缺少完整可用的冻结参考文字，保留原题')
    ids, has_images = _text_resources(row)
    correction = get_correction(connection, version)
    if correction:
        ids = [*ids, correction['id']]
    context = {
        'source_id': design_id, 'question_version_id': version, 'question': row['prompt'],
        'category_path': row['category_path'], 'reference': row['reference_text'],
        'reference_ids': ids, 'reference_correction': correction, 'evidence_review': True, 'structured_wording': True,
        'design_context_version': SCOPED_DESIGN_CONTEXT,
        **({'reference_scope': 'text_only'} if has_images else {}),
    }
    if excerpts := reference_excerpt_options(context):
        context['reference_excerpt_options'] = excerpts
    return context
