from typing import Any
from urllib.parse import SplitResult

import anyio
import httpx2

from nightshift import outbound
from nightshift.errors import Invalid
from nightshift.oauth.clients import parse_document

TIMEOUT_SECONDS = 5
MAX_DOCUMENT_BYTES = 16 * 1024
INVALID_URL = "The app's client_id isn't a valid metadata document URL."
UNREACHABLE = "Nightshift couldn't load the app's metadata document. Try again from the app."


def is_document_url(client_id: str) -> bool:
    return client_id.startswith("https://")


async def fetch_client(url: str) -> dict[str, Any]:
    parts = outbound.split_url(url, INVALID_URL)
    try:
        with anyio.fail_after(TIMEOUT_SECONDS):
            address = await outbound.public_address(parts.hostname or "", UNREACHABLE)
            body = await _download(parts, address)
    except (OSError, UnicodeError, httpx2.HTTPError, httpx2.InvalidURL) as error:
        raise Invalid(UNREACHABLE) from error
    return parse_document(body, url)


async def _download(parts: SplitResult, address: str) -> bytes:
    request = outbound.pinned(parts, address, {"Accept": "application/json", "Accept-Encoding": "identity"})
    async with outbound.client(TIMEOUT_SECONDS) as http, http.stream("GET", **request) as response:
        if response.status_code != 200:
            raise Invalid(UNREACHABLE)
        body = bytearray()
        async for chunk in response.aiter_raw():
            body += chunk
            if len(body) > MAX_DOCUMENT_BYTES:
                raise Invalid(UNREACHABLE)
    return bytes(body)
