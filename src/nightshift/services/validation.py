import re
from urllib.parse import urlsplit

from nightshift import secret_text
from nightshift.errors import Invalid

HOST = re.compile(r"[a-z0-9-]+(?:\.[a-z0-9-]+)+(?::[0-9]+)?")


def text(value: str, field: str, limit: int, *, required: bool = True) -> str:
    cleaned = secret_text.hide(value.replace("\x00", "").encode(errors="replace").decode()).strip()
    if required and not cleaned:
        raise Invalid(f"{field} can't be empty.")
    if len(cleaned) > limit:
        raise Invalid(f"{field} is {len(cleaned)} characters. The limit is {limit}. Shorten it and try again.")
    return cleaned


def line(value: str, field: str, limit: int) -> str:
    return text(" ".join(value.split()), field, limit)


def link(value: str, field: str, limit: int) -> str:
    """An address the owner can open. It leads where it seems to: no login part, backslash or lookalike letters."""
    cleaned = text(value, field, limit, required=False)
    if not cleaned:
        return ""
    refusal = Invalid(f"{field} must be a full web address that starts with https://. Fix it or leave it out.")
    if not cleaned.isascii() or not cleaned.isprintable() or set(cleaned) & set(' \\"<>'):
        raise refusal
    try:
        parts = urlsplit(cleaned)
    except ValueError:
        raise refusal from None
    if parts.scheme != "https" or not HOST.fullmatch(parts.netloc.lower()):
        raise refusal
    return cleaned
