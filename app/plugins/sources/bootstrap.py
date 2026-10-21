import json
import sqlite3

from app.config import initial_sources_path
from app.learning.source_links import _docx_url_matches_document, _valid_feishu_document_url
from app.storage.transactions import transaction


def load_initial_sources():
    path = initial_sources_path()
    if not path.exists():
        return []
    sources = json.loads(path.read_text(encoding='utf-8'))['sources']
    if not isinstance(sources, list) or any(not isinstance(row, list) or len(row) != 4
            or not all(isinstance(value, str) and value for value in row)
            or row[3] not in {'code', 'theory'} for row in sources):
        raise ValueError('本地题源配置格式不正确')
    if (any(not row[0].strip() or not row[1].strip() or not _valid_feishu_document_url(row[2])
            for row in sources)
            or len({row[0] for row in sources}) != len(sources)
            or len({row[1] for row in sources}) != len(sources)):
        raise ValueError('本地题源配置包含无效地址或重复标识')
    for _, document_id, url, _ in sources:
        if not _docx_url_matches_document(url, document_id):
            raise ValueError('本地题源配置的 Docx 链接与文档标识不一致')
    return sources


def register_initial_sources(connection: sqlite3.Connection) -> int:
    sources = load_initial_sources()
    with transaction(connection):
        for source_id, document_id, _, question_type in sources:
            saved = connection.execute(
                'SELECT document_id,question_type,identity FROM source WHERE id=?', (source_id,),
            ).fetchone()
            if saved is not None:
                if saved['document_id'] != document_id:
                    raise ValueError('本地题源配置的来源标识已属于另一文档')
                if saved['question_type'] != question_type or saved['identity'] != 'bot':
                    raise ValueError('本地题源配置的题型或读取身份与已登记来源不一致')
            saved = connection.execute('SELECT id FROM source WHERE document_id=?', (document_id,)).fetchone()
            if saved is not None and saved['id'] != source_id:
                raise ValueError('本地题源配置的文档已使用另一来源标识')
        connection.executemany(
            "INSERT OR IGNORE INTO source(id, document_id, wiki_url, question_type) VALUES (?, ?, ?, ?)", sources)
        for source_id, _, _, _ in sources:
            connection.execute("INSERT INTO source_provenance VALUES (?,'explicit') "
                               "ON CONFLICT(source_id) DO UPDATE SET origin='explicit'", (source_id,))
    return connection.execute("SELECT COUNT(*) FROM source").fetchone()[0]
