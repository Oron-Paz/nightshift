import re
import unicodedata
from collections.abc import Iterator
from dataclasses import dataclass
from itertools import takewhile
from urllib.parse import quote, unquote, urldefrag, urlsplit

from nightshift import limits
from nightshift.quoting import SAFE_CHARACTERS, one_line

LONGEST = 2000
LONGEST_HOST = 260
CANDIDATE = re.compile(r"(?<!\w)https?://[^\s<>\"“”‘’`|\\^{}]+", re.IGNORECASE)
HOST = re.compile(r"(?:[a-z0-9_](?:[a-z0-9_-]*[a-z0-9_])?\.)+[a-z0-9](?:[a-z0-9-]*[a-z0-9])?")
KEPT_AS_TYPED = "%/:?#[]@!$&'()*+,;=~-._"
CLOSERS = ".,;:!?'*…。，、！？；：）」』】"
BRACKETS = {")": "(", "]": "["}
FILE_ENDING = re.compile(r"\.(?:html?|php|aspx?)$", re.IGNORECASE)


@dataclass(frozen=True)
class Link:
    """A web address. The text is what a reader sees, and always starts with the site it really opens."""

    text: str
    url: str
    host: str

    @property
    def page(self) -> str:
        return re.sub(r"^http://", "https://", urldefrag(self.url).url)

    @property
    def path(self) -> str:
        parts = unquote(urlsplit(self.url).path).split("/")
        words = [one_line(re.sub(r"[-_+]+", " ", FILE_ENDING.sub("", part))) for part in parts]
        words = [word for word in words if word]
        named = [number for number, word in enumerate(words) if any(map(str.isalpha, word))]
        return " / ".join(words[named[-1] :] if named else words)


def plain(host: str) -> str:
    return host.partition(":")[0].removeprefix("www.")


def parse(typed: str) -> Link | None:
    try:
        parts = urlsplit(typed)
        port = parts.port
        if len(typed) > LONGEST or len(parts.netloc) > LONGEST_HOST or "@" in parts.netloc:
            return None
        named = parts.hostname or ""
        host = named if named.isascii() else named.encode("idna").decode().lower()
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not HOST.fullmatch(host):
        return None
    place = f"{host}:{port}" if port else host
    rest = typed[len(parts.scheme) + 3 + len(parts.netloc) :]
    url = f"{parts.scheme}://{place}{quote(rest, safe=KEPT_AS_TYPED)}"
    return Link(typed if named == host else url, url, place)


def pieces(text: str) -> list[str | Link]:
    """Text split into plain words and links, in order. Joining the plain words and typed links gives it back."""
    found: list[str | Link] = []
    end = 0
    for start, typed in _candidates(text):
        if link := parse(typed):
            found += [text[end:start], link]
            end = start + len(typed)
    return [piece for piece in [*found, text[end:]] if piece]


def pages(text: str) -> list[Link]:
    found: dict[str, Link] = {}
    for piece in pieces(text):
        if isinstance(piece, Link):
            found.setdefault(piece.page, piece)
    return list(found.values())[: limits.LINKS_PER_TEXT]


def _candidates(text: str) -> Iterator[tuple[int, str]]:
    for match in CANDIDATE.finditer(text):
        yield match.start(), _trimmed("".join(takewhile(_is_visible, match[0])))


def _is_visible(char: str) -> bool:
    return SAFE_CHARACTERS[ord(char)] == char and unicodedata.category(char) != "Zs"


def _trimmed(typed: str) -> str:
    while typed:
        last = typed[-1]
        unopened = last in BRACKETS and typed.count(last) > typed.count(BRACKETS[last])
        if last not in CLOSERS and not unopened:
            break
        typed = typed[:-1]
    return typed
