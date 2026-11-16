from datetime import datetime
from typing import Literal
from urllib.parse import urlencode

from fastapi import APIRouter, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from app.core.pages import page_context
from app.learning.learning_clock import local_now
from app.learning.review import review_hint_flags
from app.plugins.review.suggestions import review_suggestions
from app.routes.dependencies import ReadDatabase as Database

REVIEW_PAGE_SIZE = 50

def _review_page_url(mastery, pages, key, target, kind, history, archive, view='all'):
    params = {'mastery': mastery, 'view':view, **pages, key: target}
    if history or archive:
        params['archive'] = kind if history else archive
    anchor = f'review-{kind}' + ('-history' if history else '')
    return '/review?' + urlencode(params) + '#' + anchor



def _review_sort_key(item):
    levels = {'unknown': 0, 'vague': 1, 'partial': 1, 'proficient': 2, None: 3}
    active = item['status'] == 'active'
    timestamp = datetime.fromisoformat(item['started_at'] if active else
                                      (item['ended_at'] or item['started_at'])).timestamp()
    return (not active, levels[item['mastery_level']], timestamp if active else -timestamp, item['id'])



def _paginate_review_rounds(rounds, mastery, pages, archive, view='all'):
    visible, pagination = [], {}
    for kind in ('code', 'theory'):
        pagination[kind] = {}
        for status, history in (('active', False), ('history', True)):
            key = kind + ('_history_page' if history else '_page')
            selected = [item for item in rounds if item['question_type'] == kind
                        and (item['status'] != 'active') == history]
            page_count = max(1, (len(selected) + REVIEW_PAGE_SIZE - 1) // REVIEW_PAGE_SIZE)
            page = min(pages[key], page_count)
            pages[key] = page
            start = (page - 1) * REVIEW_PAGE_SIZE
            visible.extend(selected[start:start + REVIEW_PAGE_SIZE])
            pagination[kind][status] = {'total': len(selected), 'page': page, 'page_count': page_count,
                                        'key': key, 'history': history}
    for kind, kind_pages in pagination.items():
        for section in kind_pages.values():
            key, page, history = section['key'], section['page'], section['history']
            section['previous_url'] = (_review_page_url(mastery, pages, key, page - 1, kind, history, archive, view)
                                       if page > 1 else None)
            section['next_url'] = (_review_page_url(mastery, pages, key, page + 1, kind, history, archive, view)
                                   if page < section['page_count'] else None)
    return visible, pagination



def configure_pages(templates):
    router = APIRouter()
    @router.get("/review", response_class=HTMLResponse)
    def review_page(request: Request, database: Database,
                    mastery: Literal['all', 'unknown', 'vague', 'partial', 'proficient', 'ungraded'] = 'all',
                    code_page: int = Query(1, ge=1), theory_page: int = Query(1, ge=1),
                    code_history_page: int = Query(1, ge=1), theory_history_page: int = Query(1, ge=1),
                    archive: Literal['code', 'theory'] | None = None,
                    view: Literal['all','suggested'] = 'all',
                    saved_task: str | None = Query(None, max_length=200)):
        database.execute('BEGIN')
        now = local_now()
        suggestions = review_suggestions(database, now=now)
        by_round = {row['review_round_id']:row for row in suggestions}
        order = {row['review_round_id']:index for index,row in enumerate(suggestions)}
        rounds = database.execute(
            "SELECT r.*, q.question_type, v.id AS question_version_id, v.prompt, v.category_path, COUNT(p.id) AS valid_pass_count, "
            "MIN(p.submitted_at) AS first_pass_at, MAX(p.submitted_at) AS last_pass_at,"
            "(SELECT m.id FROM mastery_assessment m WHERE m.question_id=r.question_id "
            "AND m.review_basis_id=r.review_basis_id ORDER BY m.rowid DESC LIMIT 1) AS mastery_id,"
            "(SELECT m.level FROM mastery_assessment m WHERE m.question_id=r.question_id "
            "AND m.review_basis_id=r.review_basis_id ORDER BY m.rowid DESC LIMIT 1) AS mastery_level "
            "FROM review_round r JOIN question q ON q.id=r.question_id "
            "JOIN question_version v ON v.id=(SELECT v2.id FROM question_version v2 "
            "WHERE v2.question_id=q.id AND v2.review_basis_id=r.review_basis_id ORDER BY v2.rowid DESC LIMIT 1) "
            "LEFT JOIN valid_review_pass p ON p.review_round_id=r.id "
            "GROUP BY r.id ORDER BY CASE WHEN r.status='active' THEN 0 ELSE 1 END,r.started_at DESC,r.id"
        ).fetchall()
        rounds = [dict(row) for row in rounds]
        for item in rounds:
            item['suggestion'] = by_round.get(item['id'])
            if (item['suggestion'] and item['suggestion'].get('phase') == 'maintenance'
                    and item['suggestion']['group'] == 'upcoming'):
                item['status'] = 'maintenance'
        if view == 'suggested':
            rounds = [item for item in rounds if item['status']!='active' or
                      (item['suggestion'] and item['suggestion']['group'] in {'due','later_today','waiting','today_complete'})]
        mastery = 'partial' if mastery == 'vague' else mastery
        if mastery != 'all':
            rounds = [item for item in rounds if
                      ('partial' if item['mastery_level'] == 'vague' else item['mastery_level'] or 'ungraded') == mastery]
        rounds.sort(key=lambda item: (item['status']!='active', order.get(item['id'], len(order)), _review_sort_key(item)))
        rounds, pagination = _paginate_review_rounds(rounds, mastery, {
            'code_page': code_page, 'theory_page': theory_page,
            'code_history_page': code_history_page, 'theory_history_page': theory_history_page,
        }, archive, view)
        today_passes, exposed_questions = review_hint_flags(database, now)
        for item in rounds:
            item['span_days'] = round((datetime.fromisoformat(item['last_pass_at']) - datetime.fromisoformat(item['first_pass_at'])).total_seconds() / 86400, 2) if item['first_pass_at'] else 0
            if item['id'] in today_passes:
                item['hint'] = '今天已记过一次独立答对，可以继续练，但不会重复计数。'
            elif item['question_id'] in exposed_questions:
                item['hint'] = '最近24小时查看过参考答案或含答案的历史记录；现在可以练，独立答对次数暂不增加。'
            else:
                item['hint'] = '先独立作答，通过后记录今天的一次进步。'
        saved = database.execute(
            "SELECT t.id,q.question_type FROM task t JOIN question q ON q.id=t.question_id "
            "WHERE t.id=? AND t.status='completed'", (saved_task,),
        ).fetchone() if saved_task else None
        return templates.TemplateResponse(
            request=request,
            name="review/review.html",
            headers={'Cache-Control':'no-store'},
            context=page_context(request, rounds=rounds, mastery_filter=mastery,
                                 pagination=pagination, open_archive=archive, review_view=view, saved=saved,
                                 suggestion_counts={group:sum(row['group']==group for row in suggestions)
                                                    for group in ('due','later_today','waiting','today_complete','upcoming')}),
        )



    @router.get("/history")
    def retired_history_page():
        return RedirectResponse('/review', status_code=307)

    return router
