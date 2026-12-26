import re
from urllib.parse import urlsplit

from fastapi import Request
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

FORM_TARGET_KEY = "form_redirect_target"
SCHEME = re.compile(r"[a-z][a-z0-9+.-]*")
HOST = re.compile(r"(?:[a-z0-9.-]+|\[[0-9a-f:.]+\])(?::[0-9]+)?")
CONTENT_SECURITY_POLICY = (
    "default-src 'none'; script-src 'self'; style-src 'self'; font-src 'self'; img-src 'self'; "
    "connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
)


def allow_form_redirect(request: Request, url: str) -> None:
    """Let forms on this page end in a redirect to url's origin. Browsers block that by default."""
    parts = urlsplit(url)
    scheme, host = parts.scheme.lower(), parts.netloc.lower()
    if scheme in ("http", "https"):
        target = f"{scheme}://{host}" if HOST.fullmatch(host) else ""
    else:
        target = f"{scheme}:" if SCHEME.fullmatch(scheme) else ""
    if not target or scheme in ("javascript", "data", "blob", "file"):
        raise ValueError("That redirect address can't be allowed.")
    setattr(request.state, FORM_TARGET_KEY, target)


class SecurityHeaders:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        state = scope.setdefault("state", {})

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                target = state.get(FORM_TARGET_KEY)
                headers = MutableHeaders(scope=message)
                headers["Content-Security-Policy"] = CONTENT_SECURITY_POLICY + (f" {target}" if target else "")
                headers["X-Content-Type-Options"] = "nosniff"
                headers["X-Frame-Options"] = "DENY"
                headers["Referrer-Policy"] = "same-origin"
                headers.setdefault("Cache-Control", _cache_policy(scope["path"]))
            await send(message)

        await self.app(scope, receive, send_with_headers)


def _cache_policy(path: str) -> str:
    return "no-cache" if path.startswith("/static/") else "no-store"
