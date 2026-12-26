import socket
from ipaddress import IPv4Address
from typing import Any
from urllib.parse import SplitResult, urlsplit

import anyio
import httpx2

from nightshift.errors import Invalid
from nightshift.oauth.clients import parse_document

TIMEOUT_SECONDS = 5
MAX_DOCUMENT_BYTES = 16 * 1024
MAX_URL = 1000
UNREACHABLE = "Nightshift couldn't load the app's metadata document. Try again from the app."


def is_document_url(client_id: str) -> bool:
    return client_id.startswith("https://")


async def fetch_client(url: str) -> dict[str, Any]:
    parts = _split(url)
    try:
        with anyio.fail_after(TIMEOUT_SECONDS):
            address = await _public_address(parts.hostname or "")
            body = await _download(parts, address)
    except (OSError, UnicodeError, httpx2.HTTPError, httpx2.InvalidURL) as error:
        raise Invalid(UNREACHABLE) from error
    return parse_document(body, url)


def _split(url: str) -> SplitResult:
    invalid = Invalid("The app's client_id isn't a valid metadata document URL.")
    if len(url) > MAX_URL or not url.isascii() or not url.isprintable() or set(url) & set(" \\#"):
        raise invalid
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        raise invalid from None
    has_dot_segments = bool({".", ".."} & set(parts.path.split("/")))
    if parts.scheme != "https" or not parts.hostname or "@" in parts.netloc or port not in (None, 443):
        raise invalid
    if parts.path in ("", "/") or has_dot_segments:
        raise invalid
    return parts


async def _public_address(host: str) -> str:
    found = await anyio.getaddrinfo(host, 443, family=socket.AF_INET, type=socket.SOCK_STREAM)
    addresses = [IPv4Address(entry[4][0]) for entry in found]
    if not addresses or any(not address.is_global or address.is_multicast for address in addresses):
        raise Invalid(UNREACHABLE)
    return str(addresses[0])


async def _download(parts: SplitResult, address: str) -> bytes:
    host = parts.hostname or ""
    target = parts._replace(netloc=address).geturl()
    headers = {"Host": host, "Accept": "application/json", "Accept-Encoding": "identity", "User-Agent": "Nightshift"}
    async with (
        httpx2.AsyncClient(follow_redirects=False, trust_env=False, timeout=TIMEOUT_SECONDS) as http,
        http.stream("GET", target, headers=headers, extensions={"sni_hostname": host}) as response,
    ):
        if response.status_code != 200:
            raise Invalid(UNREACHABLE)
        body = bytearray()
        async for chunk in response.aiter_raw():
            body += chunk
            if len(body) > MAX_DOCUMENT_BYTES:
                raise Invalid(UNREACHABLE)
    return bytes(body)
