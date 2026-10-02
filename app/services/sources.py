import re
import sqlite3
from urllib.parse import urlsplit

from app.adapters.lark_cli import LarkCliClient, LarkCliResponseError
from app.storage.ids import new_id
from app.storage.transactions import atomic

WIKI_TOKEN_PATTERN = re.compile(r"/wiki/([A-Za-z0-9]+)")
DOCX_TOKEN_PATTERN = re.compile(r"/docx/([A-Za-z0-9]+)")


class SourceRegistrationError(RuntimeError):
    """A source URL cannot be registered safely."""


def inspect_and_register_source(
    connection: sqlite3.Connection,
    url: str,
    question_type: str,
    identity: str = "bot",
    client: LarkCliClient | None = None,
) -> str:
    if not _valid_feishu_document_url(url):
        raise SourceRegistrationError("请填写飞书 Wiki 或 Docx 文档的完整 HTTPS 链接")
    result = (client or LarkCliClient()).run_read(
        ["drive", "+inspect", "--url", url, "--as", identity]
    )
    if not isinstance(result.data, dict) or result.data.get("type") != "docx":
        raise SourceRegistrationError("这个链接未指向可读取的 Docx 文档，请检查文档类型与权限")
    token = result.data.get("token")
    if not isinstance(token, str) or not token.strip():
        raise LarkCliResponseError('source inspection did not return a document token')
    if not _docx_url_matches_document(url, token):
        raise LarkCliResponseError('source inspection token does not match the Docx URL')
    return register_source(connection, url, token, question_type, identity)


@atomic
def register_source(
    connection: sqlite3.Connection,
    url: str,
    document_id: str,
    question_type: str,
    identity: str = "bot",
) -> str:
    if question_type not in {"code", "theory"}:
        raise SourceRegistrationError("question type must be code or theory")
    if identity not in {"bot", "user"}:
        raise SourceRegistrationError("identity must be fixed to bot or user")
    if not _valid_feishu_document_url(url):
        raise SourceRegistrationError("请填写飞书 Wiki 或 Docx 文档的完整 HTTPS 链接")
    if not document_id.strip():
        raise SourceRegistrationError("document ID is required")
    if not _docx_url_matches_document(url, document_id):
        raise SourceRegistrationError('Docx 链接与读取结果不是同一文档，请核对来源')
    existing = connection.execute(
        "SELECT s.id,s.question_type,s.identity,s.wiki_url,p.origin FROM source s "
        "LEFT JOIN source_provenance p ON p.source_id=s.id WHERE s.document_id=?",
        (document_id,),
    ).fetchone()
    if existing is not None:
        if existing['question_type'] != question_type:
            raise SourceRegistrationError('该文档已按另一题型登记，请检查已有来源')
        if existing['identity'] != identity:
            raise SourceRegistrationError('该文档已按另一读取身份登记，请检查已有来源')
        old_valid = _valid_feishu_document_url(existing['wiki_url'])
        try:
            old_url = urlsplit(existing['wiki_url'])
            old_wiki = WIKI_TOKEN_PATTERN.fullmatch(old_url.path.rstrip('/'))
        except ValueError:
            old_url, old_wiki = None, None
        if not old_valid and not old_wiki:
            # A damaged old URL may still prove that its registered scope was a Wiki root.
            old_wiki = WIKI_TOKEN_PATTERN.search(existing['wiki_url'])
        new_url = urlsplit(url)
        new_wiki = WIKI_TOKEN_PATTERN.fullmatch(new_url.path.rstrip('/'))
        child_only = (existing['origin'] in {'discovered', 'legacy_unknown'}
                      and connection.execute('SELECT 1 FROM source_tree_member WHERE source_id=? '
                                             'AND root_source_id!=? LIMIT 1',
                                             (existing['id'], existing['id'])).fetchone()
                      and not connection.execute('SELECT 1 FROM source_tree_member WHERE root_source_id=? LIMIT 1',
                                                 (existing['id'],)).fetchone())
        if old_wiki and not new_wiki and not child_only:
            raise SourceRegistrationError('已有 Wiki 递归范围，不能静默缩小为单篇 Docx')
        if old_wiki and new_wiki and (old_wiki[1] != new_wiki[1]
                                     or (old_valid and old_url.hostname != new_url.hostname)):
            raise SourceRegistrationError('不同 Wiki 入口指向同一文档，请先确认同步范围')
        connection.execute('UPDATE source SET wiki_url=?,enabled=1 WHERE id=?', (url, existing['id']))
        connection.execute("INSERT INTO source_provenance VALUES (?,'explicit') "
                           "ON CONFLICT(source_id) DO UPDATE SET origin='explicit'", (existing['id'],))
        return str(existing["id"])
    source_id = new_id("source")
    connection.execute(
        "INSERT INTO source(id, document_id, wiki_url, question_type, identity) "
        "VALUES (?, ?, ?, ?, ?)",
        (source_id, document_id, url, question_type, identity),
    )
    connection.execute("INSERT INTO source_provenance VALUES (?,'explicit')", (source_id,))
    return source_id


def _valid_feishu_document_url(url: str) -> bool:
    if not isinstance(url, str) or any(char.isspace() or ord(char) < 32 or char == '\\' for char in url):
        return False
    try:
        parsed = urlsplit(url)
        valid_host = parsed.hostname and (parsed.hostname == 'feishu.cn' or parsed.hostname.endswith('.feishu.cn'))
        if (parsed.scheme != 'https' or not valid_host or parsed.username is not None
                or parsed.password is not None or parsed.port not in {None, 443}):
            return False
    except ValueError:
        return False
    return (WIKI_TOKEN_PATTERN.fullmatch(parsed.path.rstrip('/')) is not None
            or DOCX_TOKEN_PATTERN.fullmatch(parsed.path.rstrip('/')) is not None)


def _docx_url_matches_document(url: str, document_id: str) -> bool:
    token = DOCX_TOKEN_PATTERN.fullmatch(urlsplit(url).path.rstrip('/'))
    return token is None or token[1] == document_id
