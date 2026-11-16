"""Shared practice scenarios with their original frozen test clock."""

import json
import sqlite3
from dataclasses import asdict
from datetime import UTC, datetime

from app.domain import QuestionDraft, Submission
from app.learning.practice import start_attempt, submit_theory
from app.learning.review import enter_review
from app.learning.sync import publish_snapshot
from tests.helpers import add_source
from tests.learning_fixtures import make_plan, pool, seed_question

NOW = datetime(2026, 9, 1, tzinfo=UTC)


def spec(kind='code', **values):
    return dict(question_source='variant', question_type=kind, mode='random',
                theme='', count=1, only_new=False, plan_id=None, **values)


def seed_pool(database, count, kind, old=0):
    pool(database, count, kind)
    rows = database.execute('SELECT id,current_version_id FROM question WHERE question_type=? ORDER BY rowid', (kind,)).fetchall()
    for row in rows[:old]:
        database.execute("UPDATE question SET first_submitted_at='2026-09-01T00:00:00+00:00' WHERE id=?", (row['id'],))
        basis = database.execute('SELECT review_basis_id FROM question_version WHERE id=?', (row['current_version_id'],)).fetchone()[0]
        enter_review(database, row['id'], basis, 'manual', datetime(2026,9,2,tzinfo=UTC))
    database.commit()
    return rows


def seed_questions(database: sqlite3.Connection) -> list[str]:
    add_source(database, "source-theory")
    database.execute("UPDATE source SET question_type='theory' WHERE id='source-theory'")
    drafts = []
    blocks = []
    for index, prompt in enumerate(["AdamW 是什么？", "SGD 如何更新？", "Adam 显存如何估算？"]):
        anchor = f"anchor-{index}"
        blocks.append({"block_id": anchor, "children": []})
        drafts.append(
            QuestionDraft(
                source_id="source-theory",
                document_id="document-source-theory",
                question_type="theory",
                source_kind="feishu",
                main_anchor_block_id=anchor,
                prompt_block_ids=(anchor,),
                reference_block_ids=(),
                category_path="计算效率问题 > 优化器",
                prompt=prompt,
                reference_text="reference",
                material_status="complete",
            )
        )
    publish_snapshot(database, "source-theory", "1", "1", blocks, drafts, "v1")
    database.commit()
    return [row[0] for row in database.execute("SELECT id FROM question ORDER BY id")]


def submitted_theory(database):
    seed_question(database, "theory")
    task = make_plan(database, "theory")
    start_attempt(database, task["id"], "daily", NOW)
    result = submit_theory(database, Submission(
        task["id"], "answer", NOW, "daily", answer_text="answer",
    ))
    return result


def seed_candidates(db, count, reference='Reference'):
    drafts = pool(db, 1, 'theory')
    snapshot = db.execute('SELECT id FROM source_snapshot WHERE source_id=?', ('source-theory',)).fetchone()[0]
    for index in range(count):
        draft = {**asdict(drafts[0]), 'prompt': f'Candidate-{index:03}', 'main_anchor_block_id': f'anchor-{index:03}',
                 'reference_text': reference(index) if callable(reference) else reference}
        db.execute('INSERT INTO parser_candidate(id,source_id,snapshot_id,main_anchor_block_id,draft_json) VALUES (?,?,?,?,?)',
                   (f'candidate-{index:03}', 'source-theory', snapshot, draft['main_anchor_block_id'], json.dumps(draft)))
    db.execute("INSERT INTO sync_run(id,source_id,started_at,status) VALUES ('budget-run','source-theory',?,'complete')",
               (datetime.now(UTC).isoformat(),))
    db.commit()
