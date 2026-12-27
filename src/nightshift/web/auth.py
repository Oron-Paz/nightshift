import hashlib
import hmac
import secrets
from urllib.parse import quote, urlsplit

from fastapi import Depends, HTTPException, Request

from nightshift.context import AppContext

OWNER_KEY = "owner"
CSRF_KEY = "csrf"
HOME = "/"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


class LoginRequired(Exception):
    def __init__(self, next_path: str) -> None:
        self.login_url = login_url(next_path)


def login_url(next_path: str) -> str:
    return f"/login?next={quote(next_path, safe='')}"


def safe_next(path: str) -> str:
    """Return path if it stays on this site, or the home page if it could lead anywhere else."""
    unsafe = not path.startswith("/") or path.startswith("//") or "\\" in path
    return HOME if unsafe or any(not char.isprintable() for char in path) else path


def is_owner(request: Request) -> bool:
    proof = request.session.get(OWNER_KEY)
    return isinstance(proof, str) and hmac.compare_digest(proof.encode(), _proof(request).encode())


def password_matches(context: AppContext, password: str) -> bool:
    expected = context.settings.owner_password.get_secret_value()
    return hmac.compare_digest(password.encode(errors="replace"), expected.encode())


def log_in(request: Request) -> None:
    request.session.clear()
    request.session[OWNER_KEY] = _proof(request)


def log_out(request: Request) -> None:
    request.session.clear()


def csrf_token(request: Request) -> str:
    return request.session.setdefault(CSRF_KEY, secrets.token_urlsafe(32))


async def require_csrf(request: Request) -> None:
    if request.method in SAFE_METHODS:
        return
    sent = request.headers.get("x-csrf-token") or (await request.form()).get("csrf_token")
    expected = request.session.get(CSRF_KEY)
    if not isinstance(sent, str) or not expected or not hmac.compare_digest(sent.encode(), expected.encode()):
        raise HTTPException(403, "This page is out of date. Reload it and try again.")


def require_owner(request: Request) -> None:
    if not is_owner(request):
        raise LoginRequired(_page_path(request))


def _page_path(request: Request) -> str:
    if request.headers.get("hx-request"):
        return _path_and_query(request.headers.get("hx-current-url", HOME))
    return _path_and_query(str(request.url) if request.method in SAFE_METHODS else request.headers.get("referer", HOME))


def _path_and_query(url: str) -> str:
    try:
        parts = urlsplit(url)
    except ValueError:
        return HOME
    return safe_next(f"{parts.path}?{parts.query}" if parts.query else parts.path)


def _proof(request: Request) -> str:
    """Tie the session to the current password, so changing the password ends every session."""
    settings = request.app.state.context.settings
    key = settings.secret_key.get_secret_value().encode()
    password = settings.owner_password.get_secret_value().encode()
    return hmac.new(key, b"owner-session:" + password, hashlib.sha256).hexdigest()


OwnerOnly = Depends(require_owner)
CsrfProtected = Depends(require_csrf)
