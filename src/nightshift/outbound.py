import logging
import socket
from ipaddress import IPv4Address
from typing import Any
from urllib.parse import SplitResult, urlsplit

import anyio
import httpx2

from nightshift.errors import Invalid

MAX_URL = 1000

logging.getLogger("httpx2").setLevel(logging.WARNING)


def split_url(url: str, refusal: str, *, needs_path: bool = True) -> SplitResult:
    invalid = Invalid(refusal)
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
    if has_dot_segments or (needs_path and parts.path in ("", "/")):
        raise invalid
    return parts


async def public_address(host: str, refusal: str) -> str:
    found = await anyio.getaddrinfo(host, 443, family=socket.AF_INET, type=socket.SOCK_STREAM)
    addresses = [IPv4Address(entry[4][0]) for entry in found]
    if not addresses or any(not address.is_global or address.is_multicast for address in addresses):
        raise Invalid(refusal)
    return str(addresses[0])


def client(timeout: float) -> httpx2.AsyncClient:
    return httpx2.AsyncClient(follow_redirects=False, trust_env=False, timeout=timeout)


def pinned(parts: SplitResult, address: str, headers: dict[str, str]) -> dict[str, Any]:
    host = parts.hostname or ""
    return {
        "url": parts._replace(netloc=address).geturl(),
        "headers": {"Host": host, "User-Agent": "NightShift", **headers},
        "extensions": {"sni_hostname": host},
    }
