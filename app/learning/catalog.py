"""Bounded, read-only list of questions available for local practice."""

from urllib.parse import urlencode

PAGE_SIZE = 50


def published_questions(connection, question_type='all', term='', page=1):
    term = term.strip()
    where = (" FROM question q JOIN question_version v ON v.id=q.current_version_id "
             "WHERE q.source_status='active' "
             "AND v.material_status IN ('complete','verified','text_complete') "
             "AND (q.source_kind='feishu' OR NULLIF(TRIM(v.reference_text),'') IS NOT NULL)")
    values = []
    if question_type != 'all':
        where += ' AND q.question_type=?'
        values.append(question_type)
    if term:
        needle = '%' + term.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'
        where += " AND (v.prompt LIKE ? ESCAPE '\\' OR v.category_path LIKE ? ESCAPE '\\')"
        values.extend((needle, needle))
    total = connection.execute('SELECT COUNT(*)' + where, values).fetchone()[0]
    page_count = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    page = min(page, page_count)
    rows = connection.execute(
        'SELECT q.id,q.question_type,q.source_kind,q.is_classic,v.prompt,v.category_path' + where +
        ' ORDER BY q.rowid DESC LIMIT ? OFFSET ?', (*values, PAGE_SIZE, (page - 1) * PAGE_SIZE),
    ).fetchall()
    def url(target):
        return '/sources?' + urlencode({'question_type': question_type, 'question_q': term,
                                        'question_page': target}) + '#published-questions'
    return {'items': rows, 'total': total, 'page': page, 'page_count': page_count,
            'question_type': question_type, 'term': term,
            'previous_url': url(page - 1) if page > 1 else None,
            'next_url': url(page + 1) if page < page_count else None}
