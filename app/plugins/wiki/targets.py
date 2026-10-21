"""Metadata and explicit practice capability for externally adopted knowledge links."""
from dataclasses import dataclass

from app.plugins.wiki.services.documents import start_question


def question_metadata(connection,identifier):
    row=connection.execute('SELECT q.id,q.current_version_id,q.source_status,q.question_type,v.prompt,v.category_path,'
        'r.id active_round_id,COALESCE(r.review_basis_id!=v.review_basis_id,0) old_basis_active '
        'FROM question q JOIN question_version v ON v.id=q.current_version_id '
        "LEFT JOIN review_round r ON r.question_id=q.id AND r.status='active' WHERE q.id=?",(identifier,)).fetchone()
    if row is None:raise ValueError('题目不存在，请重新选择。')
    return dict(row)


def find_questions(connection,term='',page=1):
    if not isinstance(term,str) or len(term)>200:raise ValueError('查找文字最多200字。')
    needle='%'+term.strip().replace('\\','\\\\').replace('%','\\%').replace('_','\\_')+'%'
    where=" FROM question q JOIN question_version v ON v.id=q.current_version_id WHERE (v.prompt LIKE ? ESCAPE '\\' OR v.category_path LIKE ? ESCAPE '\\')"
    args=(needle,needle);total=connection.execute('SELECT count(*)'+where,args).fetchone()[0]
    pages=max(1,(total+29)//30);page=min(max(1,page),pages)
    return {'items':[dict(row) for row in connection.execute('SELECT q.id,q.current_version_id version_id,q.source_status,v.prompt,v.category_path,v.material_status'+where+
        ' ORDER BY q.id LIMIT 30 OFFSET ?',(*args,(page-1)*30))],'page':page,'page_count':pages,'total':total}


@dataclass(frozen=True)
class Practice:
    review_start: object
    interview_start: object

    def __call__(self,connection,question_id,expected_version_id,review_choice,expected_round_id,key):
        return start_question(connection,question_id,expected_version_id,review_choice,expected_round_id,key,
                              self.review_start,self.interview_start)
