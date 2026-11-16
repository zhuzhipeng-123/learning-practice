"""Synthetic learning facts shared by review and source tests."""
import sqlite3
from dataclasses import replace
from datetime import UTC, date, datetime

from app.domain import QuestionDraft
from app.learning.learning_clock import local_date
from app.learning.sync import publish_snapshot
from app.plugins.today.tasks import create_daily_plan
from app.storage.ids import new_id
from tests.helpers import add_source
from tests.source_fixtures import blocks, draft

NOW = datetime(2026,10,20,8,tzinfo=UTC)


def pool(database, count=5, kind='theory'):
    source = 'source-' + kind
    add_source(database, source)
    database.execute('UPDATE source SET question_type=? WHERE id=?', (kind, source))
    drafts = [replace(draft(), source_id=source, document_id='document-' + source, question_type=kind,
                      category_path='Old module', prompt=f'Question {i}', main_anchor_block_id=f'q{i}') for i in range(count)]
    publish_snapshot(database, source, '1', '1', blocks(), drafts, 'v1')
    return drafts


def seed_question(database: sqlite3.Connection, question_type: str) -> str:
    source_id = f"source-{question_type}"
    add_source(database, source_id)
    database.execute("UPDATE source SET question_type=? WHERE id=?", (question_type, source_id))
    draft = QuestionDraft(
        source_id=source_id,
        document_id=f"document-{source_id}",
        question_type=question_type,  # type: ignore[arg-type]
        source_kind="feishu",
        main_anchor_block_id=f"anchor-{question_type}",
        prompt_block_ids=(f"anchor-{question_type}",),
        reference_block_ids=(f"reference-{question_type}",),
        category_path="category",
        prompt=f"{question_type} prompt",
        reference_text=f"{question_type} reference",
        material_status="complete",
    )
    blocks = [{"block_id": f"anchor-{question_type}", "children": []}]
    publish_snapshot(database, source_id, "1", "1", blocks, [draft], "v1")
    database.commit()
    return database.execute(
        "SELECT id FROM question WHERE question_type=?",
        (question_type,),
    ).fetchone()[0]


def make_plan(database: sqlite3.Connection, question_type: str) -> sqlite3.Row:
    targets = (1, 0) if question_type == "code" else (0, 1)
    result = create_daily_plan(
        database,
        date(2026, 9, 11),
        targets[0],
        targets[1],
        {},
        "plan-key",
        random_seed=4,
    )
    return database.execute("SELECT * FROM task WHERE id=?", (result["tasks"][0]["id"],)).fetchone()



def publish_paths(db, paths, *, source_id='classify-source', revision='1', kind='theory'):
    if not db.execute('SELECT 1 FROM source WHERE id=?',(source_id,)).fetchone():
        add_source(db,source_id)
        db.execute('UPDATE source SET question_type=? WHERE id=?',(kind,source_id))
    drafts = [QuestionDraft(source_id, 'document-'+source_id, kind, 'feishu',
                            f'anchor-{index}', (f'anchor-{index}',), (f'reference-{index}',),
                            path, f'Explain topic {index}', f'Reference {index}', 'complete')
              for index,path in enumerate(paths)]
    blocks = [{'block_id':f'anchor-{index}','children':[]} for index in range(len(paths))]
    publish_snapshot(db,source_id,revision,revision,blocks,drafts,'classify-test')
    db.commit()
    return [dict(row) for row in db.execute('SELECT q.id,q.current_version_id,b.source_id FROM question q '
                                           'JOIN source_binding b ON b.question_id=q.id WHERE b.source_id=? ORDER BY q.rowid',
                                           (source_id,))]


def context(db,question_id,version_id=None):
    return db.execute('SELECT v.* FROM question q JOIN question_version v ON v.id=COALESCE(?,q.current_version_id) '
                       'WHERE q.id=?',(version_id,question_id)).fetchone()


def task(db,question_id,at=NOW,version_id=None):
    version = context(db,question_id,version_id)
    timestamp = at.isoformat() if isinstance(at,datetime) else at
    db.execute("INSERT OR IGNORE INTO daily_plan(id,plan_date,timezone,created_at) VALUES ('evidence-plan','2026-10-20','Asia/Shanghai',?)",
               (NOW.isoformat(),))
    task_id = new_id('task')
    db.execute("INSERT INTO task VALUES (?,?,?,?,'review','added','completed',?,?,?,NULL)",
               (task_id,'evidence-plan',question_id,version['id'],timestamp,timestamp,timestamp))
    return task_id


def attempt(db,question_id,at=NOW,*,answer='PRIVATE STUDENT ANSWER',code=None,version_id=None,round_id=None,draft=False):
    task_id = task(db,question_id,at,version_id)
    version = context(db,question_id,version_id)
    timestamp = at.isoformat() if isinstance(at,datetime) else at
    attempt_id = new_id('attempt')
    db.execute('INSERT INTO attempt(id,task_id,question_version_id,review_round_id,entry_mode,started_at,submitted_at,'
               'activity_date,answer_text,code_self_result,note,request_key) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',
               (attempt_id,task_id,version['id'],round_id,'review',timestamp,None if draft else timestamp,
                local_date(at).isoformat() if isinstance(at,datetime) else '2026-10-20',answer,code,'PRIVATE NOTE',attempt_id))
    return attempt_id


def evaluate(db,attempt_id,verdict,*,at=NOW,adopted=True,human=False):
    evaluation_id = new_id('evaluation')
    if adopted:
        db.execute('UPDATE evaluation SET adopted=0 WHERE attempt_id=?',(attempt_id,))
    db.execute("INSERT INTO evaluation VALUES (?,?,'complete',?,'PRIVATE SCORING DETAILS','fake','frozen','frozen',?,NULL,?,?)",
               (evaluation_id,attempt_id,verdict,at.isoformat(),int(adopted),int(human)))
    return evaluation_id


def mastery(db,question_id,at=NOW,*,attempt_id=None,version_id=None,level='partial'):
    mastery_id = new_id('mastery')
    db.execute('INSERT INTO mastery_assessment VALUES (?,?,?,?,?,?,?)',
               (mastery_id,question_id,context(db,question_id,version_id)['review_basis_id'],attempt_id,
                level,mastery_id,at.isoformat()))
    return mastery_id


def review(db,question_id,at=NOW,*,version_id=None,status='active',reason=None):
    round_id = new_id('round')
    db.execute('INSERT INTO review_round VALUES (?,?,?,?,?,?,?,?)',
               (round_id,question_id,context(db,question_id,version_id)['review_basis_id'],status,'synthetic',
                at.isoformat(),at.isoformat() if status!='active' else None,reason))
    return round_id


def new_version(db,question_id,*,same_basis=False,current=True):
    old = context(db,question_id)
    values = list(old)
    values[0] = new_id('version')
    values[8] = new_id('hash')
    if not same_basis:
        values[3] = new_id('basis')
        values[5] = 'NEW PRIVATE REFERENCE'
        db.execute('INSERT INTO review_basis VALUES (?,?,?,?)',(values[3],question_id,new_id('basis_hash'),NOW.isoformat()))
    db.execute('INSERT INTO question_version VALUES ('+','.join('?' for _ in values)+')',values)
    if current:
        db.execute('UPDATE question SET current_version_id=? WHERE id=?',(values[0],question_id))
    return values[0]


def dialogue(db,question_id,*,version_id=None,at=NOW):
    task_id = task(db,question_id,at,version_id)
    session = new_id('session')
    db.execute("INSERT INTO interview_session VALUES (?,?,?,'active',?,NULL)",
               (session,task_id,context(db,question_id,version_id)['id'],at.isoformat()))
    db.execute("INSERT INTO interview_turn VALUES (?,?,'user','PRIVATE INTERVIEW ANSWER',?)",
               (new_id('turn'),session,at.isoformat()))
    return session
