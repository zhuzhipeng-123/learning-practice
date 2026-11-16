"""Reference trust belongs to a frozen version, never to a generation job."""
import json
import re

from app.learning.materials import material_closure

EXPLICIT_REFERENCE_GAP = re.compile(
    r"(?:无法|不能|不足以|难以)(?:直接|准确|唯一|据此)?(?:确定|判断|得出|推断)"
    r"|(?:信息|条件|数据|资料|依据)(?:明显)?不足"
    r"|(?:cannot|can't|unable to)\s+(?:determine|conclude|infer)"
    r"|insufficient\s+to\s+(?:determine|conclude|infer)"
    r"|(?:insufficient|not enough)\s+(?:information|data|evidence)"
    r"|underdetermined",
    re.IGNORECASE,
)


def reference_explicitly_indeterminate(reference_text: str | None) -> bool:
    """Conservatively hold an answer when its reference disclaims a conclusion."""
    return bool(reference_text and EXPLICIT_REFERENCE_GAP.search(reference_text))


def assessment_reference(connection, version_id, reference_text, material_status):
    from app.learning.reference_corrections import get_correction

    resources = connection.execute(
        'SELECT reference_ids_json,materials_json FROM version_resources WHERE version_id=?', (version_id,),
    ).fetchone()
    state = verification(connection, version_id)
    correction = get_correction(connection, version_id)
    reference_ids = json.loads(resources['reference_ids_json']) if resources else []
    if correction:
        reference_ids.append(correction['id'])
    text = assessment_text(reference_text, material_status, state['verified'],
                           resources['materials_json'] if resources else None)
    return {'reference_text': text, 'reference_verification': state,
            'reference_correction': correction, 'reference_ids': reference_ids}


def assessment_text(reference_text, material_status, verified, materials_json):
    if not verified or material_status not in {'complete', 'verified', 'text_complete'}:
        return None
    if materials_json and any(
        item.get('role') == 'reference' and item.get('kind') == 'media'
        for item in material_closure(json.loads(materials_json))
    ):
        return None
    return reference_text


def verification(connection, version_id):
    row = connection.execute('SELECT q.source_kind,r.verified,r.evidence,r.created_at FROM question_version v '
        'JOIN question q ON q.id=v.question_id LEFT JOIN reference_verification r ON r.version_id=v.id '
        'WHERE v.id=?', (version_id,)).fetchone()
    if row is None:
        raise ValueError('题目版本不存在')
    verified = bool(row['verified']) if row['verified'] is not None else row['source_kind'] == 'feishu'
    kind = 'source' if row['source_kind'] == 'feishu' else 'human' if verified else 'unverified'
    return {'verified': verified, 'kind': kind, 'human_verified': kind == 'human',
            'evidence': row['evidence'], 'verified_at': row['created_at']}


def save_verification(connection, version_id, verified, created_at):
    connection.execute('INSERT INTO reference_verification VALUES (?,?,?,?)',
        (version_id, int(verified), '用户核对本版本题干与参考答案' if verified else '尚未独立核对', created_at))
