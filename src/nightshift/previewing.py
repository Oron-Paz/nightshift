import logging
from threading import Event
from urllib.parse import urljoin, urlsplit

import anyio
import httpx2

from nightshift import links, outbound, pictures, webpage
from nightshift.context import AppContext
from nightshift.errors import Invalid
from nightshift.services import previews
from nightshift.services.previews import Found, Job

PAUSE_SECONDS = 1
TIMEOUT_SECONDS = 10
MAX_REDIRECTS = 3
MAX_PAGE_BYTES = 1024 * 1024
MAX_PICTURE_BYTES = 1536 * 1024
REDIRECTS = {301, 302, 303, 307, 308}
PAGE_TYPES = {"text/html", "application/xhtml+xml"}
REFUSED = "That page can't be previewed."
USER_AGENT = "Mozilla/5.0 (compatible; LinkPreview/1.0)"
FAILURES = (Invalid, OSError, ValueError, httpx2.HTTPError, httpx2.InvalidURL)

log = logging.getLogger(__name__)


def run(context: AppContext, stop: Event) -> None:
    while not stop.wait(PAUSE_SECONDS):
        try:
            work(context)
        except Exception as error:
            log.warning("Link previews paused for a moment: %s", type(error).__name__)


def work(context: AppContext) -> None:
    with context.database.transaction() as session:
        jobs = previews.start(session)
    if jobs:
        anyio.run(_work_on, context, jobs)


async def _work_on(context: AppContext, jobs: list[Job]) -> None:
    async def one(job: Job) -> None:
        try:
            found = await fetch(job.url)
        except Exception as error:
            log.warning("A link preview failed: %s", type(error).__name__)
            found = None
        with context.database.transaction() as session:
            previews.finish(session, job, found, now=context.now())

    async with anyio.create_task_group() as tasks:
        for job in jobs:
            tasks.start_soon(one, job)


async def fetch(url: str) -> Found | None:
    try:
        with anyio.fail_after(TIMEOUT_SECONDS):
            address, body = await _download(url, MAX_PAGE_BYTES, wants_page=True)
    except FAILURES:
        return None
    page = None if _was_turned_away(url, address) else webpage.read(body, address)
    if page is None:
        return None
    picture = await _picture(page.picture) if page.picture else None
    return Found(page, landed_on=urlsplit(address).hostname or "", picture=picture)


def _was_turned_away(asked: str, answered: str) -> bool:
    """Whether the site answered with a page above the one asked for, as many do when a page is gone."""
    wanted, got = urlsplit(asked), urlsplit(answered)
    folders = [[part for part in parts.path.split("/") if part] for parts in (wanted, got)]
    is_above = len(folders[1]) < len(folders[0]) and folders[0][: len(folders[1])] == folders[1]
    return is_above and links.plain(wanted.hostname or "") == links.plain(got.hostname or "")


async def _picture(url: str) -> bytes | None:
    try:
        with anyio.fail_after(TIMEOUT_SECONDS):
            _, body = await _download(url, MAX_PICTURE_BYTES, wants_page=False)
    except FAILURES:
        return None
    return body if pictures.media_type(body) else None


async def _download(url: str, most: int, *, wants_page: bool) -> tuple[str, bytes]:
    """The address that answered and its content. A long page is cut short, and a long picture is refused."""
    accept = "text/html" if wants_page else "image/webp,image/png,image/jpeg,image/gif"
    headers = {"Accept": accept, "Accept-Encoding": "identity", "User-Agent": USER_AGENT}
    for _ in range(MAX_REDIRECTS + 1):
        parts = outbound.split_url(url, REFUSED, needs_path=False)
        address = await outbound.public_address(parts.hostname or "", REFUSED)
        request = outbound.pinned(parts, address, headers)
        async with outbound.client(TIMEOUT_SECONDS) as http, http.stream("GET", **request) as response:
            if response.status_code in REDIRECTS:
                url = _next(url, response.headers.get("location", ""))
                continue
            kind = response.headers.get("content-type", "").partition(";")[0].strip().lower()
            encoding = response.headers.get("content-encoding", "identity").strip().lower()
            if response.status_code != 200 or encoding != "identity" or (wants_page and kind not in PAGE_TYPES):
                raise Invalid(REFUSED)
            body = bytearray()
            async for chunk in response.aiter_raw():
                body += chunk
                if len(body) > most:
                    if not wants_page:
                        raise Invalid(REFUSED)
                    break
            return url, bytes(body[:most])
    raise Invalid(REFUSED)


def _next(url: str, location: str) -> str:
    link = links.parse(urljoin(url, location))
    if not location or link is None or not link.url.startswith("https://"):
        raise Invalid(REFUSED)
    return link.page
