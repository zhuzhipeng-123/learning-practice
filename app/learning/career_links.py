"""Retained title-only backlinks and explanation exposure, independent of bridge code."""
import hashlib
import json
from urllib.parse import urlencode

from app.learning.exposure import expose_questions


def _metadata(row):
    item=dict(row)
    item['source_url']=('/career/materials?'+urlencode({'resume_version_id':row['source_resume_version_id'],'claim_id':row['claim_id']})+'#dossier-claim'
        if row['claim_id'] else '/career/interviews/'+row['source_session_id'])
    item['target_url']=('/wiki?'+urlencode({'topic_id':row['topic_id']})+'#wiki-topic-title' if row['topic_id']
        else '/questions/'+row['question_id']+'/history')
    return item


def link_metadata(connection,*,claim_id=None,session_id=None,topic_id=None,question_id=None,page=1):
    selectors=[('claim_id',claim_id),('source_session_id',session_id),('topic_id',topic_id),('question_id',question_id)]
    supplied=[(column,value) for column,value in selectors if value is not None]
    if len(supplied)>1:raise ValueError('一次只查询一个关联来源或目标。')
    where=' WHERE archived=0'
    args=[]
    if supplied:
        column,value=supplied[0];where+=' AND '+column+'=?';args.append(value)
    total=connection.execute('SELECT count(*) FROM career_knowledge_link'+where,args).fetchone()[0]
    pages=max(1,(total+19)//20);page=min(max(1,page),pages)
    rows=[]
    for row in connection.execute('SELECT * FROM career_knowledge_link'+where+' ORDER BY rowid DESC LIMIT 20 OFFSET ?',(*args,(page-1)*20)):
        rows.append(_metadata(row))
    return {'items':rows,'total':total,'page':page,'page_count':pages}


def question_link_metadata(connection,question_ids):
    """One bounded batch for the displayed Wiki cards, never a query per card."""
    result={identifier:{'items':[],'total':0} for identifier in question_ids}
    for row in connection.execute('SELECT * FROM (SELECT l.*,count(*) OVER(PARTITION BY question_id) total,'
        'row_number() OVER(PARTITION BY question_id ORDER BY rowid DESC) position '
        'FROM career_knowledge_link l WHERE archived=0 AND question_id IN (SELECT value FROM json_each(?))) '
        'WHERE position<=3 ORDER BY question_id,position',(json.dumps(list(result)),)):
        value=result[row['question_id']];value['total']=row['total'];value['items'].append(_metadata(row))
    return result


def expose_feedback_links(connection,feedback_id,happened_at):
    """Caller holds the reveal transaction; its immutable receipt freezes this union."""
    ids=[row[0] for row in connection.execute(
        'SELECT question_id FROM career_knowledge_link WHERE feedback_id=? AND archived=0 AND question_id IS NOT NULL '
        'UNION SELECT q.question_id FROM career_knowledge_link l JOIN wiki_topic_question q ON q.topic_id=l.topic_id '
        'WHERE l.feedback_id=? AND l.archived=0 AND q.active=1 '
        'UNION SELECT v.question_id FROM career_knowledge_link l JOIN wiki_topic t ON t.id=l.topic_id '
        'JOIN wiki_topic_citation c ON c.revision_id=t.current_revision_id '
        'JOIN question_version v ON v.id=c.question_version_id WHERE l.feedback_id=? AND l.archived=0 '
        'ORDER BY 1',(feedback_id,feedback_id,feedback_id))]
    expose_questions(connection,ids,happened_at)
    return {'exposed_at':happened_at,'exposed_question_ids':ids,'exposed_question_count':len(ids),
            'exposed_question_hash':hashlib.sha256(json.dumps(ids).encode()).hexdigest()}
