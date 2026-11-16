"""Pure synthetic source blocks and drafts shared by parser and sync tests."""

from app.domain import QuestionDraft


def text_block(block_id: str, content: str) -> dict:
    return {
        "block_id": block_id,
        "block_type": 2,
        "text": {"elements": [{"text_run": {"content": content}}]},
    }


def heading(block_id: str, level: int, content: str) -> dict:
    return {
        "block_id": block_id,
        "block_type": level + 2,
        f"heading{level}": {"elements": [{"text_run": {"content": content}}]},
    }


def draft(prompt: str = "Move zeroes", reference: str = "Use two pointers") -> QuestionDraft:
    return QuestionDraft(
        source_id="source-code",
        document_id="document-source-code",
        question_type="code",
        source_kind="feishu",
        main_anchor_block_id="anchor-move-zero",
        prompt_block_ids=("anchor-move-zero", "image-move-zero"),
        reference_block_ids=("reference-move-zero",),
        category_path="hot100 > Move Zeroes",
        prompt=prompt,
        reference_text=reference,
        material_status="complete",
    )


def blocks(text: str = "Move zeroes") -> list[dict[str, object]]:
    return [
        {"block_id": "root", "children": ["anchor-move-zero"]},
        {"block_id": "anchor-move-zero", "children": [], "text": text},
    ]


def node(token, parent='', child=False, title=None, kind='docx'):
    return {'node_token': token, 'parent_node_token': parent, 'space_id': 'space',
            'obj_token': f'doc-{token}', 'obj_type': kind, 'title': title or token, 'has_child': child}


def native_table_blocks(unsupported=False):
    tail = [{'block_id': 'gap', 'block_type': 999}] if unsupported else []
    return [
        heading('module', 1, 'Data'), heading('q', 3, 'How is the matrix interpreted?'),
        {'block_id': 'table', 'block_type': 31, 'children': ['c1', 'c2', 'c3', 'c4'],
         'table': {'property': {'row_size': 2, 'column_size': 2,
                                'merge_info': [{'row': 0, 'column': 0, 'row_span': 1, 'column_span': 2}]}}},
        {'block_id': 'c1', 'block_type': 32, 'children': ['t1']}, text_block('t1', 'name'),
        {'block_id': 'c2', 'block_type': 32, 'children': ['t2']}, text_block('t2', 'value'),
        {'block_id': 'c3', 'block_type': 32, 'children': ['t3']}, text_block('t3', 'a,b'),
        {'block_id': 'c4', 'block_type': 32, 'children': ['image', *[item['block_id'] for item in tail]]},
        {'block_id': 'image', 'block_type': 27, 'image': {'token': 'cell-image'}}, *tail,
    ]


def review_text_block(key, text, kind=2):
    name = {2: 'text', 3: 'heading1', 4: 'heading2', 5: 'heading3'}.get(kind, 'text')
    return {'block_id': key, 'block_type': kind,
            name: {'elements': [{'text_run': {'content': text}}]}}
