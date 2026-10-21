"""Read one-hop topic relations and citation backlinks without revealing notes."""
import math
import unicodedata
from collections import defaultdict

from app.plugins.wiki.evidence import _snapshot, topic_summaries
from app.plugins.wiki.services.topics import read_topics

NEIGHBORS_PER_PAGE = 29
LANES = {'parent':0,'prerequisite':1,'child':2,'related':3,'dependent':4}


def topic_tree(topics):
    """Keep siblings adjacent even when global title order differs from the tree."""
    by_id = {row['id']:dict(row) for row in topics}
    children = defaultdict(list)
    for row in by_id.values():
        children[row['parent_id'] if row['parent_id'] in by_id else None].append(row)
    for values in children.values():
        values.sort(key=lambda row:(row['sort_order'],row['title'],row['id']))
    flat,roots,visited = [],[],set()
    # Iteration also keeps deeply nested saved navigation usable.
    for root in [*children[None],*by_id.values()]:
        if root['id'] in visited:
            continue
        stack = [(root,0,None)]
        while stack:
            row,depth,parent = stack.pop()
            if row['id'] in visited:
                continue
            visited.add(row['id'])
            value = {**row,'depth':depth,'children':[]}
            flat.append(value)
            (parent['children'] if parent else roots).append(value)
            stack.extend((child,depth+1,value) for child in reversed(children[row['id']]))
    return roots,flat


def _title_lines(value):
    lines,line,units = [],'',0
    for character in value:
        width = 2 if unicodedata.east_asian_width(character) in {'W','F'} else 1
        if units+width>26:
            lines.append(line)
            if len(lines)==2:
                return [lines[0],lines[1][:-1]+'…']
            line,units = '',0
        line += character
        units += width
    if line:
        lines.append(line)
    return lines or ['未命名主题']


def _backlinks(connection, topic_id, page):
    where = (' FROM wiki_topic t JOIN wiki_topic_citation c ON c.revision_id=t.current_revision_id '
             'JOIN question_version v ON v.id=c.question_version_id JOIN question q ON q.id=v.question_id '
             'WHERE t.id!=? AND v.question_id IN (SELECT question_id FROM wiki_topic_question '
             'WHERE topic_id=? AND active=1)')
    total = connection.execute('SELECT COUNT(DISTINCT t.id)'+where,(topic_id,topic_id)).fetchone()[0]
    page_count = max(1,math.ceil(total/NEIGHBORS_PER_PAGE))
    page = min(page,page_count)
    items = [dict(row) for row in connection.execute('SELECT t.id,t.title,t.archived,t.version,'
        'COUNT(DISTINCT v.question_id) question_count,'
        'COUNT(DISTINCT CASE WHEN v.id!=q.current_version_id THEN v.id END) older_version_count'+where+
        ' GROUP BY t.id ORDER BY t.sort_order,t.title,t.id LIMIT ? OFFSET ?',
        (topic_id,topic_id,NEIGHBORS_PER_PAGE,(page-1)*NEIGHBORS_PER_PAGE))]
    return {'total':total,'page':page,'page_count':page_count,'items':items}


def relation_view(connection,topic_id,*,page=1,backlink_page=1,now=None,summaries=None):
    if type(page) is not int or page<1 or type(backlink_page) is not int or backlink_page<1:
        raise ValueError('关系页码无效')
    with _snapshot(connection):
        topics = {row['id']:row for row in read_topics(connection,include_archived=True)}
        if topic_id not in topics:
            raise ValueError('主题不存在')
        center = topics[topic_id]
        neighbors,seen = {},set()
        def add(other_id,kind,lane,source,target,label):
            if other_id is None or other_id==topic_id:
                return
            key = (kind,source,target)
            if key in seen:
                return
            seen.add(key)
            other = topics[other_id]
            node = neighbors.setdefault(other_id,{**other,'lane':lane,'relations':[]})
            if LANES[lane]<LANES[node['lane']]:
                node['lane'] = lane
            node['relations'].append({'kind':kind,'from_id':source,'to_id':target,'label':label,
                                     'from_version':topics[source]['version'],'to_version':topics[target]['version']})
        add(center['parent_id'],'contains','parent',center['parent_id'],topic_id,'上级主题')
        for row in topics.values():
            if row['parent_id']==topic_id:
                add(row['id'],'contains','child',topic_id,row['id'],'子主题')
        for row in connection.execute('SELECT * FROM wiki_topic_relation WHERE from_topic_id=? OR to_topic_id=?',
                                       (topic_id,topic_id)):
            source,target,kind = row['from_topic_id'],row['to_topic_id'],row['kind']
            if kind=='related':
                source,target = sorted((source,target))
                other = target if source==topic_id else source
                add(other,kind,'related',source,target,'相关主题')
            elif target==topic_id:
                add(source,kind,'prerequisite',source,target,'前置主题')
            else:
                add(target,kind,'dependent',source,target,'后续主题')
        ordered = sorted(neighbors.values(),key=lambda row:(LANES[row['lane']],row['sort_order'],row['title'],row['id']))
        page_count = max(1,math.ceil(len(ordered)/NEIGHBORS_PER_PAGE))
        page = min(page,page_count)
        visible = ordered[(page-1)*NEIGHBORS_PER_PAGE:page*NEIGHBORS_PER_PAGE]
        counts = dict(summaries or {})
        missing = [value for value in [topic_id,*[row['id'] for row in visible]] if value not in counts]
        if missing:
            counts.update(topic_summaries(connection,missing,now=now))
        for row in [center,*visible]:
            row['summary'] = counts.get(row['id'],{'total_unique':0,'reinforce':0})
            row['lines'] = _title_lines(row['title'])
        nodes,edges,height = _layout(center,visible)
        total_edges = sum(len(row['relations']) for row in ordered)
        return {'topic_id':topic_id,'center':center,'items':visible,'nodes':nodes,'edges':edges,
                'width':900,'height':height,'page':page,'page_count':page_count,
                'total_neighbors':len(ordered),'remaining_neighbors':len(ordered)-len(visible),
                'total_edges':total_edges,'remaining_edges':total_edges-len(edges),
                'backlinks':_backlinks(connection,topic_id,backlink_page)}


def _layout(center,visible):
    lanes = defaultdict(list)
    for row in visible:
        lanes[row['lane']].append(row)
    right = [*lanes['related'],*lanes['dependent']]
    band = max(len(lanes['prerequisite']),len(right),1)*106
    center.update(x=340,y=132+(band-84)/2)
    for index,row in enumerate(lanes['parent']):
        row.update(x=340,y=20+index*106)
    for values,x in ((lanes['prerequisite'],20),(right,660)):
        for index,row in enumerate(values):
            row.update(x=x,y=132+index*106)
    child_top = 132+band+60
    for index,row in enumerate(lanes['child']):
        row.update(x=[20,340,660][index%3],y=child_top+(index//3)*106)
    nodes = [center,*visible]
    by_id = {row['id']:row for row in nodes}
    edges = []
    for neighbor in visible:
        for relation in neighbor['relations']:
            start,end = by_id[relation['from_id']],by_id[relation['to_id']]
            if relation['kind']=='contains' and start['id']==center['id']:
                route_y = child_top-25
                points = [(start['x']+110,start['y']+84),(start['x']+110,route_y),
                          (end['x']+110,route_y),(end['x']+110,end['y'])]
            elif relation['kind']=='contains':
                points = [(start['x']+110,start['y']+84),(end['x']+110,end['y'])]
            else:
                left_to_right = start['x']<end['x']
                points = [(start['x']+(220 if left_to_right else 0),start['y']+42),
                          (end['x']+(0 if left_to_right else 220),end['y']+42)]
            edges.append({**relation,'points':' '.join(f'{x:g},{y:g}' for x,y in points)})
    height = max(row['y']+84 for row in nodes)+24
    return nodes,edges,height
