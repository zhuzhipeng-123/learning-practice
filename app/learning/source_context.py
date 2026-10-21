"""Locate physical headings in a version's frozen snapshot without remote reads."""
import json
from collections import defaultdict
from urllib.parse import quote, urlsplit, urlunsplit

from app.learning.source_links import _valid_feishu_document_url
from app.parsers.block_tree import ordered_blocks
from app.parsers.docx import _visible_title, block_text, heading_level


def source_contexts(connection, version_ids):
    ids = sorted(set(version_ids))
    if not ids:
        return {}
    chains = list(connection.execute(
        'WITH RECURSIVE parents AS (SELECT question_id,base_version_id parent FROM question_derivation '
        'UNION SELECT d.question_id,s.question_version_id FROM interview_derivation d '
        'JOIN interview_session s ON s.id=d.session_id JOIN question_version frozen ON frozen.id=s.question_version_id '
        'AND frozen.question_id=d.parent_question_id JOIN task t ON t.id=s.task_id AND t.question_id=d.parent_question_id), '
        'walk(root,id,depth,trail) AS (SELECT value,value,0,json_array(value) FROM json_each(?) '
        'UNION ALL SELECT w.root,p.parent,w.depth+1,json_insert(w.trail,\'$[#]\',p.parent) '
        'FROM walk w JOIN question_version v ON v.id=w.id JOIN question q ON q.id=v.question_id '
        "JOIN parents p ON p.question_id=q.id WHERE q.source_kind='derived' AND w.depth<16 "
        'AND p.parent NOT IN (SELECT value FROM json_each(w.trail))) '
        'SELECT w.root,w.depth,v.*,q.source_kind,q.question_type FROM walk w '
        'JOIN question_version v ON v.id=w.id JOIN question q ON q.id=v.question_id', (json.dumps(ids),)))
    originals = defaultdict(list)
    for row in chains:
        if row['source_kind']=='feishu' and row['snapshot_id']:
            originals[row['root']].append(row)
    snapshots = {row['id']:dict(row) for row in connection.execute(
        'SELECT ss.*,s.wiki_url AS source_url FROM source_snapshot ss JOIN source s ON s.id=ss.source_id '
        'WHERE ss.id IN (SELECT value FROM json_each(?))',
        (json.dumps(sorted({row['snapshot_id'] for row in chains if row['snapshot_id']})),))}
    bindings = defaultdict(set)
    for row in connection.execute('SELECT source_id,question_id,main_anchor_block_id,anchor_aliases_json FROM source_binding '
        'WHERE source_id IN (SELECT value FROM json_each(?))',
        (json.dumps(sorted({row['source_id'] for row in snapshots.values()})),)):
        bindings[(row['source_id'],row['question_id'])].add(row['main_anchor_block_id'])
        try:
            aliases = json.loads(row['anchor_aliases_json'])
            if isinstance(aliases,list):
                bindings[(row['source_id'],row['question_id'])].update(value for value in aliases if isinstance(value,str))
        except (ValueError,TypeError):
            pass
    resources = {row['version_id']:row['reference_ids_json'] for row in connection.execute(
        'SELECT version_id,reference_ids_json FROM version_resources WHERE version_id IN '
        '(SELECT value FROM json_each(?))', (json.dumps(sorted({row['id'] for row in chains})),))}
    indexed = {}
    result = {}
    initials = {row['root']:row for row in chains if row['depth']==0}
    for version_id in ids:
        record = {'h1':None,'h2':None,'url':None,'derived':False,'available':False,
                  'label':'原题目录','reason':'旧数据缺少可证明的原文定位信息'}
        initial = initials.get(version_id)
        if initial and initial['source_kind']=='derived':
            record.update(label='原文目录不可确认',reason='这道派生题尚无可证明的冻结源题版本')
        candidates = originals[version_id]
        if len(candidates)!=1:
            result[version_id] = record
            continue
        version = candidates[0]
        record.update(derived=bool(version['depth']),label='源题目录' if version['depth'] else '原题目录')
        snapshot = snapshots.get(version['snapshot_id'])
        if not snapshot:
            result[version_id] = record
            continue
        if snapshot['id'] not in indexed:
            try:
                blocks = ordered_blocks(json.loads(snapshot['blocks_json']))
                paths, headings = {},{}
                for index,block in enumerate(blocks):
                    level = heading_level(block)
                    if level:
                        paths = {key:value for key,value in paths.items() if key<level}
                        paths[level] = block_text(block)
                        headings[str(block['block_id'])] = (index,dict(paths))
                indexed[snapshot['id']] = (blocks,headings)
            except (ValueError,TypeError,KeyError,AttributeError):
                indexed[snapshot['id']] = ([],{})
        blocks,headings = indexed[snapshot['id']]
        anchors = bindings[(snapshot['source_id'],version['question_id'])] & headings.keys()
        if len(anchors)>1:
            anchors = {anchor for anchor in anchors if
                       _visible_title(block_text(blocks[headings[anchor][0]]),version['question_type'])==version['prompt']}
        if len(anchors)>1:
            try:
                saved_references = json.loads(resources.get(version['id'],'[]'))
                references = set(saved_references) if isinstance(saved_references,list) and all(isinstance(value,str) for value in saved_references) else set()
            except (ValueError,TypeError):
                references = set()
            matches = set()
            for anchor in anchors:
                index = headings[anchor][0]
                level = heading_level(blocks[index])
                section = set()
                for block in blocks[index+1:]:
                    if heading_level(block) and heading_level(block)<=level:
                        break
                    section.add(str(block['block_id']))
                if references and references<=section:
                    matches.add(anchor)
            anchors = matches
        if len(anchors)==1:
            anchor = next(iter(anchors))
            paths = headings[anchor][1]
            record.update(h1=paths.get(1),h2=paths.get(2),available=True,
                          reason='按本次冻结源题版本定位；在线原文可能已更新')
            if _valid_feishu_document_url(snapshot['source_url']):
                url = urlsplit(snapshot['source_url'])
                record['url'] = urlunsplit((url.scheme,url.netloc,url.path,url.query,quote(anchor,safe='')))
        result[version_id] = record
    return result
