import hmac
import secrets
from urllib.parse import quote

from fastapi import Depends, HTTPException, Request

from nightshift.context import AppContext

OWNER_KEY = "owner"
CSRF_KEY = "csrf"


class LoginRequired(Exception):
    def __init__(self, next_path: str) -> None:
        self.login_url = f"/login?next={quote(next_path, safe='')}"


def is_owner(request: Request) -> bool:
    return request.session.get(OWNER_KEY) is True


def password_matches(context: AppContext, password: str) -> bool:
    expected = context.settings.owner_password.get_secret_value()
    return hmac.compare_digest(password.encode(), expected.encode())


def log_in(request: Request) -> None:
    request.session.clear()
    request.session[OWNER_KEY] = True


def log_out(request: Request) -> None:
    request.session.clear()


def csrf_token(request: Request) -> str:
    return request.session.setdefault(CSRF_KEY, secrets.token_urlsafe(32))


async def require_csrf(request: Request) -> None:
    sent = request.headers.get("x-csrf-token") or (await request.form()).get("csrf_token")
    expected = request.session.get(CSRF_KEY)
    if not isinstance(sent, str) or not expected or not hmac.compare_digest(sent.encode(), expected.encode()):
        raise HTTPException(403, "This page is out of date. Reload it and try again.")


def require_owner(request: Request) -> None:
    if not is_owner(request):
        path = request.url.path if request.method == "GET" else "/"
        query = f"?{request.url.query}" if request.method == "GET" and request.url.query else ""
        raise LoginRequired(path + query)


OwnerOnly = Depends(require_owner)
CsrfProtected = Depends(require_csrf)
