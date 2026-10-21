class CareerInterviewError(ValueError):
    """Invalid bounded interview input."""


class CareerInterviewConflict(RuntimeError):
    """Observed interview state has changed; keep the draft."""


def supported_text(value):
    """SQLite text must be UTF-8 encodable and must not contain a NUL terminator."""
    if not isinstance(value,str) or chr(0) in value:return False
    try:value.encode('utf-8')
    except UnicodeEncodeError:return False
    return True
