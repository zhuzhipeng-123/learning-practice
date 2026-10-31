import random
from datetime import UTC, datetime
from itertools import combinations

import pytest

from app.core.idempotency import IdempotencyConflictError
from app.learning.learning_clock import local_today
from app.learning.review import enter_review
from app.plugins.today.current_practice import confirmed_daily_preference_plan, draw_daily_batch
from app.plugins.today.tasks import _balance_mix, _select_questions
from tests.test_student_workflow import pool


def seed_pool(database, count, kind, old=0):
    pool(database, count, kind)
    rows = database.execute('SELECT id,current_version_id FROM question WHERE question_type=? ORDER BY rowid', (kind,)).fetchall()
    for row in rows[:old]:
        database.execute("UPDATE question SET first_submitted_at='2026-09-01T00:00:00+00:00' WHERE id=?", (row['id'],))
        basis = database.execute('SELECT review_basis_id FROM question_version WHERE id=?', (row['current_version_id'],)).fetchone()[0]
        enter_review(database, row['id'], basis, 'manual', datetime(2026,9,2,tzinfo=UTC))
    database.commit()
    return rows


def new_ids(database):
    return {r[0] for r in database.execute('SELECT id FROM question WHERE first_submitted_at IS NULL')}


def test_daily_mix_is_global_across_types_and_fixed_modules(database):
    seed_pool(database, 10, 'code', 5)
    theory = seed_pool(database, 20, 'theory', 10)
    for index, row in enumerate(theory):
        database.execute('UPDATE question_version SET category_path=? WHERE id=?',
                         ('Alpha' if index % 2 else 'Beta', row['current_version_id']))
    database.commit()
    fresh = new_ids(database)
    selections = set()
    for seed in range(20):
        selected, shortages = _select_questions(database, 2, 8, {'Alpha': 4, 'Beta': 4}, random.Random(seed))
        assert len(selected) == 10 and not shortages
        assert sum(r['id'] in fresh for r in selected) == 6
        assert sum(r['question_type'] == 'code' for r in selected) == 2
        assert sum(r['category_path'] == 'Alpha' for r in selected) == 4
        assert sum(r['category_path'] == 'Beta' for r in selected) == 4
        assert len({r['id'] for r in selected}) == 10
        selections.add(frozenset(r['id'] for r in selected))
    assert len(selections) > 1


@pytest.mark.parametrize('scarce_kind', ['code', 'theory'])
def test_daily_mix_can_compensate_for_class_scarcity_in_one_type(database, scarce_kind):
    seed_pool(database, 5 if scarce_kind == 'code' else 10, 'code', 0 if scarce_kind == 'code' else 5)
    seed_pool(database, 5 if scarce_kind == 'theory' else 10, 'theory', 0 if scarce_kind == 'theory' else 5)
    fresh = new_ids(database)
    for seed in range(10):
        selected, shortages = _select_questions(database, 5, 5, {}, random.Random(seed))
        assert len(selected) == 10 and not shortages
        assert sum(r['id'] in fresh for r in selected) == 6
        assert sum(r['question_type'] == 'code' for r in selected) == 5


@pytest.mark.parametrize('count,expected', [(1,1),(2,1),(3,2),(4,2),(5,3),(6,4),(9,5)])
def test_daily_mix_rounding(database, count, expected):
    seed_pool(database, 20, 'code', 10)
    selected, _ = _select_questions(database, count, 0, {}, random.Random(7))
    assert sum(row['is_new'] for row in selected) == expected


@pytest.mark.parametrize('old', [0,10])
def test_daily_mix_supplements_missing_class(database, old):
    seed_pool(database, 10, 'code', old)
    selected, shortages = _select_questions(database, 5, 0, {}, random.Random(7))
    assert len(selected) == 5 and not shortages
    assert sum(row['is_new'] for row in selected) == (0 if old else 5)


def test_mix_matches_exhaustive_feasibility_oracle():
    for seed in range(80):
        rng = random.Random(seed)
        candidates = [{'id': str(i), 'question_type':'code' if i < 3 else 'theory',
            'category_path':rng.choice(['Alpha','Beta','Other']), 'is_new':rng.randrange(2)} for i in range(9)]
        quotas = {'Alpha':1,'Beta':1}
        minima = {path: min(1,sum(row['question_type']=='theory' and row['category_path']==path for row in candidates)) for path in quotas}
        feasible = [list(rows) for rows in combinations(candidates,6) if
            sum(row['question_type']=='code' for row in rows)==2 and
            all(sum(row['question_type']=='theory' and row['category_path']==path for row in rows)>=n for path,n in minima.items())]
        best = min(abs(sum(row['is_new'] for row in rows)-4) for rows in feasible)
        for selected in rng.sample(feasible, min(6,len(feasible))):
            _balance_mix(selected,candidates,quotas,None,rng)
            assert abs(sum(row['is_new'] for row in selected)-4)==best
            assert sum(row['question_type']=='code' for row in selected)==2
            assert all(sum(row['question_type']=='theory' and row['category_path']==path for row in selected)>=n for path,n in minima.items())


@pytest.mark.parametrize('percent,old', [(0,0),(25,2),(40,3),(50,4),(75,6),(100,8)])
def test_eight_questions_configurable_old_percentage(database,percent,old):
    seed_pool(database,30,'code',15)
    batch=draw_daily_batch(database,local_today(),8,0,{},'ratio','',old_percent=percent)
    assert batch['composition']['old']==old
    assert batch['composition']['new']==8-old
    assert batch['old_percent']==percent
    assert confirmed_daily_preference_plan(database,local_today())['old_percent']==percent
    assert draw_daily_batch(database,local_today(),8,0,{},'ratio','',old_percent=percent)==batch
    with pytest.raises(IdempotencyConflictError):
        draw_daily_batch(database,local_today(),8,0,{},'ratio','',old_percent=(percent+1)%101)


@pytest.mark.parametrize('percent', [-1,101,1.5,True])
def test_invalid_ratio_cannot_retire_current_tasks(database,percent):
    seed_pool(database,10,'code',5)
    batch=draw_daily_batch(database,local_today(),8,0,{},'original','')
    with pytest.raises(ValueError):
        draw_daily_batch(database,local_today(),8,0,{},'invalid','original',old_percent=percent)
    assert database.execute("SELECT COUNT(*) FROM task WHERE status='pending'").fetchone()[0]==8
    assert batch['old_percent']==40


def test_configurable_ratio_respects_types_and_fixed_quotas(database):
    seed_pool(database,10,'code',5)
    theory=seed_pool(database,20,'theory',10)
    for index,row in enumerate(theory):
        database.execute('UPDATE question_version SET category_path=? WHERE id=?',
                         ('Alpha' if index%2 else 'Beta',row['current_version_id']))
    for percent in (0,20,50,80,100):
        rows,_=_select_questions(database,2,8,{'Alpha':4,'Beta':4},random.Random(7),old_percent=percent)
        assert sum(not row['is_new'] for row in rows)==percent//10
        assert sum(row['question_type']=='code' for row in rows)==2
        assert sum(row['category_path']=='Alpha' for row in rows)==4
        assert sum(row['category_path']=='Beta' for row in rows)==4
