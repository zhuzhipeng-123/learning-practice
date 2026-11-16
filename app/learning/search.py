"""Find local learning material without rendering references or saved answers."""
import json
from urllib.parse import quote, urlencode

from app.learning.source_display import source_displays
from app.learning.source_links import _valid_feishu_document_url
from app.parsers.docx import block_text

PAGE_SIZE = 25

SOURCE_MATCHES = """
SELECT 'source' AS kind, q.id, v.prompt, v.category_path, NULL AS task_id, NULL AS stamp, 0 AS has_note,
       0 AS has_answer, q.question_type
FROM question q JOIN question_version v ON v.id=q.current_version_id
WHERE q.source_kind='feishu' AND q.source_status='active'
  AND (instr(lower(v.prompt),lower(:term)) OR instr(lower(v.category_path),lower(:term))
       OR instr(lower(v.reference_text),lower(:term)))
"""
RECORD_MATCHES = """
SELECT 'record' AS kind, a.id, v.prompt, v.category_path, t.id AS task_id, a.submitted_at AS stamp,
       trim(coalesce(a.note,''))!='' AS has_note, trim(coalesce(a.answer_text,''))!='' AS has_answer, q.question_type
FROM attempt a JOIN task t ON t.id=a.task_id JOIN question_version v ON v.id=a.question_version_id
JOIN question q ON q.id=t.question_id
WHERE a.submitted_at IS NOT NULL
  AND (instr(lower(a.note),lower(:term)) OR instr(lower(a.answer_text),lower(:term)))
"""


def _matching_documents(connection, term):
    documents = []
    for row in connection.execute(
        "SELECT s.id,s.wiki_url,ss.blocks_json FROM source_sync_state st "
        "JOIN source s ON s.id=st.source_id JOIN source_snapshot ss ON ss.id=st.snapshot_id "
        "WHERE s.enabled=1 AND ss.complete=1 ORDER BY s.id",
    ):
        if not _valid_feishu_document_url(row['wiki_url']):
            continue
        for block in json.loads(row['blocks_json']):
            if term.casefold() in block_text(block).casefold() and block.get('block_id'):
                url = row['wiki_url'].split('#', 1)[0] + '#' + quote(block['block_id'], safe='')
                documents.append((row['id'], url))
                break
    return documents


def learning_search(connection, term, scope, page):
    term = term.strip()
    result = {'term': term, 'scope': scope, 'items': [], 'documents': [], 'page': page,
              'previous_url': None, 'next_url': None}
    if not term:
        return result
    queries = {'all': (SOURCE_MATCHES, RECORD_MATCHES), 'source': (SOURCE_MATCHES,), 'record': (RECORD_MATCHES,)}
    matches = ' UNION ALL '.join(queries[scope])
    offset = (page - 1) * PAGE_SIZE
    rows = connection.execute(
        'SELECT * FROM (' + matches + ') ORDER BY kind DESC,stamp DESC,id LIMIT :limit OFFSET :offset',
        {'term': term, 'limit': PAGE_SIZE + 1, 'offset': offset},
    ).fetchall()
    documents = _matching_documents(connection, term) if scope != 'record' else []
    if documents[offset:offset + PAGE_SIZE]:
        labels = source_displays(connection)
        result['documents'] = [(labels[source]['label'], url) for source, url in documents[offset:offset + PAGE_SIZE]]
    result['items'] = rows[:PAGE_SIZE]

    def url(target):
        return '/search?' + urlencode({'q': term, 'scope': scope, 'page': target})

    if page > 1:
        result['previous_url'] = url(page - 1)
    if len(rows) > PAGE_SIZE or len(documents) > offset + PAGE_SIZE:
        result['next_url'] = url(page + 1)
    return result
