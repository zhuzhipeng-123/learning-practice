"""Resident validation for saved source links, even without the source workflow."""

import re
from urllib.parse import urlsplit

WIKI_TOKEN_PATTERN = re.compile(r"/wiki/([A-Za-z0-9]+)")
DOCX_TOKEN_PATTERN = re.compile(r"/docx/([A-Za-z0-9]+)")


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
