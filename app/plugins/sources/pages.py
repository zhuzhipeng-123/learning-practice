import json
import sqlite3
from typing import Annotated, Literal
from urllib.parse import quote, urlencode, urlsplit, urlunsplit

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse

from app.core.pages import page_context
from app.learning.dashboard import module_tree
from app.learning.materials import material_closure
from app.learning.source_display import source_displays
from app.learning.source_links import _valid_feishu_document_url
from app.plugins.sources.source_coverage import coverage
from app.storage.dependencies import get_readonly_database

ReadDatabase = Annotated[sqlite3.Connection, Depends(get_readonly_database)]

def _candidate_match_details(database, candidates):
    ids = list(dict.fromkeys(question_id for candidate in candidates
                             for question_id in candidate['draft'].get('match_question_ids', [])))
    matches = {}
    for start in range(0, len(ids), 500):
        batch = ids[start:start + 500]
        placeholders = ','.join('?' for _ in batch)
        rows = database.execute(
            "SELECT q.id,v.prompt,v.category_path FROM question q JOIN question_version v "
            f"ON v.id=q.current_version_id WHERE q.id IN ({placeholders})", batch,
        )
        matches.update({row['id']: dict(row) for row in rows})
    for candidate in candidates:
        candidate['match_questions'] = [matches[question_id] for question_id in
                                        candidate['draft'].get('match_question_ids', []) if question_id in matches]



def _candidate_reference_material_state(draft):
    records = [item for item in material_closure(draft.get('materials') or [])
               if item.get('role') == 'reference']
    asset_kinds = {'media', 'sheet', 'table'}
    assets = [item for item in records if item.get('kind') in asset_kinds]
    ordered = [item for item in records if item.get('kind') == 'ordered_content']
    required = set()
    for item in ordered:
        nodes = item.get('nodes')
        if not isinstance(nodes, list):
            return 'incomplete'
        for node in nodes:
            if not isinstance(node, dict):
                return 'incomplete'
            if node.get('kind') in asset_kinds:
                if not node.get('block_id'):
                    return 'incomplete'
                required.add((node['kind'], str(node['block_id'])))
    if not assets and not required:
        return 'none'
    archived = {(item['kind'], str(item['block_id'])) for item in assets if item.get('block_id')}
    return ('complete' if required <= archived and all(item.get('status') == 'complete' for item in assets + ordered)
            else 'incomplete')



def configure_pages(templates):
    router = APIRouter()

    @router.get("/sources", response_class=HTMLResponse)
    def sources_page(request: Request, database: ReadDatabase,
                     after: str | None = Query(None, min_length=1, max_length=200),
                     before: str | None = Query(None, min_length=1, max_length=200),
                     question_type: Literal['all', 'code', 'theory'] = 'all',
                     question_q: str = Query('', max_length=100),
                     question_page: int = Query(1, ge=1)):
        from app.learning.catalog import published_questions
        if after and before:
            raise HTTPException(422, '请使用上一页或下一页，不要同时指定两个方向')
        sources = []
        names = source_displays(database)
        for row in database.execute("SELECT s.*,COALESCE(p.origin,'legacy_unknown') AS entry_origin,"
                                    "EXISTS(SELECT 1 FROM source_tree_member m WHERE m.source_id=s.id "
                                    "AND m.root_source_id!=s.id AND m.status='missing') AS missing_parent,"
                                    "EXISTS(SELECT 1 FROM source_tree_member m WHERE m.source_id=s.id "
                                    "AND m.root_source_id!=s.id AND m.status='active') AS active_parent "
                                    "FROM source s LEFT JOIN source_provenance p ON p.source_id=s.id ORDER BY s.id"):
            source = dict(row)
            source['display'] = names[row['id']]
            source['safe_url'] = row['wiki_url'] if _valid_feishu_document_url(row['wiki_url']) else None
            source['needs_scope_confirmation'] = (row['entry_origin'] == 'legacy_unknown' and
                                                   row['missing_parent'] and not row['active_parent'])
            sources.append(source)
        where = " FROM parser_candidate WHERE status='pending'"
        candidate_total = database.execute('SELECT COUNT(*)' + where).fetchone()[0]
        clause, values = (' AND id>?', (after,)) if after else (' AND id<?', (before,)) if before else ('', ())
        order = 'DESC' if before else 'ASC'
        candidate_rows = database.execute('SELECT *' + where + clause + f' ORDER BY id {order} LIMIT 100', values).fetchall()
        if before:
            candidate_rows.reverse()
        previous_url = next_url = None
        if candidate_rows:
            first, last = candidate_rows[0]['id'], candidate_rows[-1]['id']
            if database.execute('SELECT 1' + where + ' AND id<? LIMIT 1', (first,)).fetchone():
                previous_url = '/sources?' + urlencode({'before': first}) + '#pending-candidates'
            if database.execute('SELECT 1' + where + ' AND id>? LIMIT 1', (last,)).fetchone():
                next_url = '/sources?' + urlencode({'after': last}) + '#pending-candidates'
        candidates = [
            {**dict(row), "draft": json.loads(row["draft_json"])} for row in candidate_rows
        ]
        _candidate_match_details(database, candidates)
        safe_urls = {source['id']: source['safe_url'] for source in sources}
        for candidate in candidates:
            candidate['reference_material_state'] = _candidate_reference_material_state(candidate['draft'])
            base_url = safe_urls.get(candidate['source_id'])
            candidate['source_url'] = (urlunsplit(urlsplit(base_url)._replace(
                fragment=quote(candidate['main_anchor_block_id'], safe=''))) if base_url else None)
        material_errors = database.execute("SELECT source_id,last_error,COUNT(*) AS count FROM source_dependency "
                                           "WHERE status='pending' GROUP BY source_id,last_error").fetchall()
        return templates.TemplateResponse(
            request=request,
            name="sources/sources.html",
            context=page_context(request, sources=sources, candidates=candidates, material_errors=material_errors,
                                 candidate_total=candidate_total, previous_url=previous_url, next_url=next_url, candidate_page=bool(after or before),
                                 catalog=published_questions(database, question_type, question_q, question_page),
                                 theory_modules=module_tree(database), code_modules=module_tree(database, 'code'),
                                 coverage={source["id"]: coverage(database, source["id"]) for source in sources if source["question_type"] == "code"}),
        )


    return router
