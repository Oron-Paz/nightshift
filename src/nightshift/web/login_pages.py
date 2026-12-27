from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, Form, Request, Response
from fastapi.responses import RedirectResponse

from nightshift.context import AppContext
from nightshift.web import auth
from nightshift.web.attempt_limiter import AttemptLimiter
from nightshift.web.templating import render

MAX_ATTEMPTS = 5
WINDOW = timedelta(minutes=15)


def add_routes(router: APIRouter, context: AppContext) -> None:
    limiter = AttemptLimiter(MAX_ATTEMPTS, WINDOW)

    @router.get("/login")
    def login_form(request: Request, next: str = auth.HOME) -> Response:
        next = auth.safe_next(next)
        if auth.is_owner(request):
            return RedirectResponse(next, status_code=303)
        response = render(request, "login.html", next=next)
        if request.headers.get("hx-request"):
            response.headers["HX-Redirect"] = auth.login_url(next)
        return response

    @router.post("/login")
    def log_in(
        request: Request, password: Annotated[str, Form()] = "", next: Annotated[str, Form()] = auth.HOME
    ) -> Response:
        next = auth.safe_next(next)
        client = request.client.host if request.client else "unknown"
        if minutes := limiter.start_attempt(client, now=context.now()):
            error = f"Too many attempts. Wait {minutes} min, then try again."
            response = render(request, "login.html", status_code=429, next=next, error=error)
            response.headers["Retry-After"] = str(minutes * 60)
            return response
        if not auth.password_matches(context, password):
            return render(request, "login.html", status_code=401, next=next, error="That password isn't right.")
        limiter.clear(client)
        auth.log_in(request)
        return RedirectResponse(next, status_code=303)

    @router.post("/logout")
    def log_out(request: Request) -> Response:
        auth.log_out(request)
        return RedirectResponse("/login", status_code=303)
