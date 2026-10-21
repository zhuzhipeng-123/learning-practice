"""Pure local source-name projection, independent of source workflow code."""
import json

from app.parsers.docx import block_text


def _page_title(raw):
    try:
        blocks = json.loads(raw)
        children = {child for block in blocks for child in block.get('children', [])}
        pages = [block for block in blocks if block.get('block_type') == 1 and block.get('block_id') not in children]
        return block_text({'text': pages[0].get('page')}) if len(pages) == 1 else ''
    except (ValueError, TypeError, KeyError, AttributeError):
        return ''


def source_displays(connection):
    # Historical migration rehearsals can project sources before alias metadata exists.
    has_aliases = connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='source_display'").fetchone()
    display_join = ('LEFT JOIN source_display d ON d.source_id=s.id ' if has_aliases else
                    'LEFT JOIN (SELECT NULL source_id,NULL alias,NULL revision) d ON 0 ')
    rows = connection.execute(
        'SELECT s.id,s.question_type,COALESCE(d.alias,\'\') alias,COALESCE(d.revision,0) revision,'
        'ss.blocks_json FROM source s ' + display_join +
        'LEFT JOIN source_sync_state st ON st.source_id=s.id LEFT JOIN source_snapshot ss ON ss.id=st.snapshot_id ORDER BY s.id').fetchall()
    paths = {}
    for row in connection.execute("SELECT m.source_id,m.path FROM source_tree_member m JOIN source r ON r.id=m.root_source_id "
                                  "WHERE m.status='active' AND r.enabled=1 AND m.obj_type='docx' ORDER BY m.root_source_id,m.path"):
        if isinstance(row['path'], str) and row['path'].strip():
            paths.setdefault(row['source_id'], row['path'].strip())
    result, unnamed = {}, {'theory': [], 'code': []}
    for row in rows:
        label, kind = (row['alias'], 'alias') if row['alias'] else (paths[row['id']], 'wiki') if row['id'] in paths else (_page_title(row['blocks_json']), 'page')
        if not label:
            kind = 'unnamed'
            unnamed[row['question_type']].append(row['id'])
        result[row['id']] = {'source_id': row['id'], 'alias': row['alias'], 'revision': row['revision'],
                             'label': label, 'kind': kind, 'unnamed': kind == 'unnamed'}
    for question_type, ids in unnamed.items():
        for index, source_id in enumerate(ids, 1):
            result[source_id]['label'] = ('未命名八股文档' if question_type == 'theory' else '未命名代码文档') + (f' {index}' if len(ids) > 1 else '')
    return result


def source_display(connection, source_id):
    value = source_displays(connection).get(source_id)
    if value is None:
        raise ValueError('来源不存在，请重新打开题库')
    return value
