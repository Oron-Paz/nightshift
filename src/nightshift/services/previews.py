from dataclasses import dataclass
from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import delete, func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from nightshift import limits, links, pictures
from nightshift.errors import NotFound
from nightshift.links import Link
from nightshift.models import LinkPreview
from nightshift.services import preferences
from nightshift.webpage import Page

CHANGING = select(func.pg_advisory_xact_lock(8_110_008))
SHARED_ENDINGS = {"ac", "co", "com", "gov", "net", "org"}


@dataclass(frozen=True)
class Job:
    id: UUID
    url: str


@dataclass(frozen=True)
class Found:
    page: Page
    landed_on: str
    picture: bytes | None


@dataclass(frozen=True)
class Card:
    """One link with whatever its page said about itself, which may be nothing."""

    link: Link
    is_loading: bool
    title: str = ""
    description: str = ""
    price: str = ""
    site: str = ""
    goes_to: str = ""
    picture: str = ""


def ask(session: Session, text: str, *, now: datetime) -> None:
    """Queue the links in a text, so their cards are ready before the owner looks."""
    if found := links.pages(text):
        _ask(session, found, now)


def cards(session: Session, text: str, *, now: datetime) -> list[Card]:
    found = links.pages(text)
    if not found or not preferences.get(session).show_link_previews:
        return []
    known = _ask(session, found, now)
    return [_card(link, known.get(link.page), now) for link in found]


def start(session: Session) -> list[Job]:
    if not preferences.get(session).show_link_previews:
        session.execute(CHANGING)
        session.execute(delete(LinkPreview))
        return []
    query = (
        select(LinkPreview.id, LinkPreview.url)
        .where(or_(LinkPreview.fetched_at.is_(None), LinkPreview.fetched_at < LinkPreview.asked_at))
        .order_by(LinkPreview.asked_at, LinkPreview.id)
        .limit(limits.PREVIEWS_AT_ONCE)
    )
    return [Job(id, url) for id, url in session.execute(query)]


def finish(session: Session, job: Job, found: Found | None, *, now: datetime) -> None:
    session.execute(CHANGING)
    preview = session.get(LinkPreview, job.id)
    if preview is None:
        return
    page = found.page if found else Page("", "", "", "", "")
    preview.fetched_at = max(now, preview.asked_at)
    preview.title, preview.description, preview.price = page.title, page.description, page.price
    preview.site = page.site
    preview.landed_on = found.landed_on if found else ""
    preview.picture = found.picture if found else None
    preview.picture_type = pictures.media_type(found.picture) if found and found.picture else None
    session.flush()
    newest = select(LinkPreview.id).order_by(LinkPreview.asked_at.desc()).limit(limits.PREVIEWS_KEPT)
    session.execute(delete(LinkPreview).where(LinkPreview.id.not_in(newest)))


def picture(session: Session, preview_id: UUID) -> tuple[bytes, str]:
    preview = session.get(LinkPreview, preview_id)
    if preview is None or not preview.picture or not preview.picture_type:
        raise NotFound("There's no picture here.")
    return preview.picture, preview.picture_type


def _ask(session: Session, found: list[Link], now: datetime) -> dict[str, LinkPreview]:
    urls = [link.page for link in found if len(link.page) <= limits.PREVIEW_URL]
    query = select(LinkPreview).where(LinkPreview.url.in_(urls)).execution_options(populate_existing=True)
    known = {preview.url: preview for preview in session.scalars(query)}
    wanted = [url for url in urls if url not in known or _is_old(known[url], now)]
    if not wanted or not preferences.get(session).show_link_previews:
        return known
    session.execute(CHANGING)
    asked = select(func.count()).where(LinkPreview.asked_at > now - limits.PREVIEW_WINDOW)
    left = max(0, limits.PREVIEWS_PER_WINDOW - (session.scalar(asked) or 0))
    for url in wanted[:left]:
        session.execute(
            insert(LinkPreview)
            .values(id=uuid4(), url=url, asked_at=now, title="", description="", price="", site="", landed_on="")
            .on_conflict_do_update(
                index_elements=[LinkPreview.url],
                set_={"asked_at": now},
                where=LinkPreview.fetched_at <= now - limits.PREVIEW_LASTS,
            )
        )
    return {preview.url: preview for preview in session.scalars(query)}


def _is_old(preview: LinkPreview, now: datetime) -> bool:
    return preview.fetched_at is not None and preview.fetched_at <= now - limits.PREVIEW_LASTS


def _card(link: Link, preview: LinkPreview | None, now: datetime) -> Card:
    if preview is None:
        return Card(link, is_loading=False)
    fetched_at = preview.fetched_at
    is_loading = fetched_at is None or fetched_at < preview.asked_at
    if fetched_at is None or not preview.title:
        return Card(link, is_loading)
    moved = links.plain(preview.landed_on) != links.plain(link.host)
    return Card(
        link,
        is_loading,
        title=preview.title,
        description=preview.description,
        price="" if _is_old(preview, now) else preview.price,
        site=preview.site if _is_named_after(preview.landed_on, preview.site) else "",
        goes_to=preview.landed_on if moved else "",
        picture=f"/previews/{preview.id}/picture?v={int(fetched_at.timestamp())}" if preview.picture_type else "",
    )


def _is_named_after(host: str, site: str) -> bool:
    """Whether the site's name for itself matches its address, so a page can't borrow another site's name."""
    labels = host.split(".")
    owner = -3 if len(labels) > 2 and len(labels[-1]) == 2 and labels[-2] in SHARED_ENDINGS else -2
    name = "".join(char for char in site.lower() if char.isalnum())
    return name == labels[owner].replace("-", "")
