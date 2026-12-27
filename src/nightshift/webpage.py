import json
import re
from dataclasses import dataclass
from decimal import Decimal
from html import unescape
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urljoin

from nightshift import limits, links
from nightshift.quoting import one_line

LONGEST_TAG = 4000
MOST_TAGS = 200
MOST_THINGS = 50
WRONG_CHARACTERS = 3
START = re.compile(r"<(?:meta|title|script)(?=[\s>])", re.IGNORECASE)
WHOLE_TAG = re.compile(r"<[a-z]+(?:[^<>\"']|\"[^\"]*\"|'[^']*')*>", re.IGNORECASE)
END = {name: re.compile(rf"</{name}", re.IGNORECASE) for name in ("title", "script")}
AMOUNT = re.compile(r"\d{1,9}(?:\.\d{1,4})?")
SYMBOLS = {"USD": "$", "EUR": "€", "GBP": "£"}
NOT_THE_PAGE = re.compile(
    r"just a moment|access denied|access to this page|attention required|robot check|not a robot|captcha"
    r"|are you (?:a )?human|human verification|pardon our interruption|security check|verify(?:ing)? you"
    r"|(?:request|you have been|temporarily) blocked|enable javascript|not found|^(?:error|40\d|50\d)\b"
    r"|^(?:log|sign) ?in\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Page:
    title: str
    description: str
    site: str
    price: str
    picture: str


class _Tag(HTMLParser):
    def __init__(self, source: str) -> None:
        super().__init__()
        self.attributes: dict[str, str] = {}
        self.feed(source)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.attributes = {name: value or "" for name, value in reversed(attrs)}


def read(body: bytes, address: str) -> Page | None:
    """What a page says about itself, or None if it looks like an error or a check for robots."""
    meta, heading, things = _scan(_decoded(body))
    named = next((thing for thing in things if _words(thing.get("name")) and _offers(thing)), {})
    offered_title = meta.get("og:title") or meta.get("twitter:title") or _words(named.get("name"))
    title = one_line(offered_title or heading)
    if not title or (not offered_title and NOT_THE_PAGE.search(title)):
        return None
    description = meta.get("og:description") or meta.get("twitter:description") or meta.get("description")
    return Page(
        title=_cut(title, limits.PREVIEW_TITLE),
        description=_cut(one_line(description or _words(named.get("description"))), limits.PREVIEW_DESCRIPTION),
        site=_cut(one_line(meta.get("og:site_name", "")), limits.NAME),
        price=_meta_price(meta) or _listed_price(things),
        picture=_picture(meta, named, address),
    )


def _decoded(body: bytes) -> str:
    text = body.decode(errors="replace")
    return body.decode("cp1252", errors="replace") if text.count("\ufffd") > WRONG_CHARACTERS else text


def _scan(text: str) -> tuple[dict[str, str], str, list[dict[str, Any]]]:
    meta: dict[str, str] = {}
    heading = ""
    things: list[dict[str, Any]] = []
    for count, start in enumerate(START.finditer(text)):
        if count >= MOST_TAGS:
            break
        tag = WHOLE_TAG.match(text, start.start(), start.start() + LONGEST_TAG)
        if not tag:
            continue
        name = start[0][1:].lower()
        if name == "title":
            heading = heading or unescape(_inside(text, tag.end(), name, LONGEST_TAG))
            continue
        attributes = _Tag(tag[0]).attributes
        if name == "meta":
            key = (attributes.get("property") or attributes.get("name") or "").strip().lower()
            meta.setdefault(key, attributes.get("content", "").strip())
        elif attributes.get("type", "").strip().lower() == "application/ld+json" and len(things) < MOST_THINGS:
            things += _things(_inside(text, tag.end(), name, len(text)))
    return meta, heading, things[:MOST_THINGS]


def _inside(text: str, start: int, name: str, longest: int) -> str:
    end = END[name].search(text, start, start + longest)
    return text[start : end.start()] if end else ""


def _things(source: str) -> list[dict[str, Any]]:
    try:
        data = json.loads(source, strict=False)
    except (ValueError, RecursionError):
        return []
    top = data if isinstance(data, list) else [data]
    graphs = [each["@graph"] for each in top if isinstance(each, dict) and isinstance(each.get("@graph"), list)]
    return [thing for group in [top, *graphs] for thing in group if isinstance(thing, dict)]


def _words(value: object) -> str:
    return unescape(value) if isinstance(value, str) else ""


def _offers(thing: dict[str, Any]) -> list[dict[str, Any]]:
    offers = thing.get("offers")
    return [offer for offer in (offers if isinstance(offers, list) else [offers]) if isinstance(offer, dict)]


def _meta_price(meta: dict[str, str]) -> str:
    for prefix in ("product:price", "og:price"):
        amount = _amount(meta.get(f"{prefix}:amount"))
        currency = _currency(meta.get(f"{prefix}:currency"))
        if amount and currency:
            return _money(amount, currency)
    return ""


def _listed_price(things: list[dict[str, Any]]) -> str:
    """The price when the page sells one thing. A list of many things has no price of its own."""
    priced = [offers for thing in things if (offers := _offers(thing))]
    if len(priced) != 1:
        return ""
    amounts = [_amount(offer.get("lowPrice") or offer.get("price")) for offer in priced[0]]
    currencies = {_currency(offer.get("priceCurrency")) for offer in priced[0]}
    known = [amount for amount in amounts if amount]
    if not known or len(currencies) != 1 or "" in currencies:
        return ""
    several = len(set(known)) > 1 or any(offer.get("lowPrice") for offer in priced[0])
    return ("From " if several else "") + _money(min(known), currencies.pop())


def _amount(value: object) -> Decimal | None:
    is_number = isinstance(value, str | int | float) and not isinstance(value, bool)
    found = AMOUNT.fullmatch(str(value).strip()) if is_number else None
    return Decimal(found[0]) or None if found else None


def _currency(value: object) -> str:
    code = value.strip().upper() if isinstance(value, str) else ""
    return code if re.fullmatch(r"[A-Z]{3}", code) else ""


def _money(amount: Decimal, currency: str) -> str:
    return SYMBOLS.get(currency, f"{currency} ") + f"{amount:,.2f}".removesuffix(".00")


def _picture(meta: dict[str, str], thing: dict[str, Any], address: str) -> str:
    image = thing.get("image")
    image = image[0] if isinstance(image, list) and image else image
    image = image.get("url") if isinstance(image, dict) else image
    named = meta.get("og:image:secure_url") or meta.get("og:image") or meta.get("twitter:image") or _words(image)
    if not named:
        return ""
    try:
        link = links.parse(urljoin(address, named))
    except ValueError:
        return ""
    return link.page if link else ""


def _cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else f"{text[: limit - 1].rstrip()}…"
