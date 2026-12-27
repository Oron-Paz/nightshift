import json
from datetime import timedelta
from urllib.parse import parse_qsl

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, PlainTextResponse, Response

from nightshift.context import AppContext
from nightshift.errors import NightshiftError
from nightshift.services import invites, preferences
from nightshift.web import joining
from nightshift.web.attempt_limiter import AttemptLimiter

MAX_BODY_BYTES = 4 * 1024
MAX_FAILURES = 20
WINDOW = timedelta(minutes=15)


async def _body(request: Request) -> bytes:
    return await request.body()


def create_router(context: AppContext) -> APIRouter:
    router = APIRouter(max_body_size=MAX_BODY_BYTES)
    limiter = AttemptLimiter(MAX_FAILURES, WINDOW)

    @router.get("/join")
    def explain() -> Response:
        with context.database.transaction() as session:
            hours = preferences.get(session).check_in_hours
        return PlainTextResponse(joining.page(context.settings.public_url, hours))

    @router.post("/join")
    def join(request: Request, body: bytes = Depends(_body)) -> Response:
        now = context.now()
        client = request.client.host if request.client else "unknown"
        if minutes := limiter.start_attempt(client, now=now):
            response = _refused(429, f"Too many attempts. Wait {minutes} min, then try again.")
            response.headers["Retry-After"] = str(int(timedelta(minutes=minutes).total_seconds()))
            return response
        code = _code(body)
        if not code:
            return _refused(400, 'Send the code in the request body as JSON: {"code": "YOUR-CODE"}')
        try:
            with context.database.transaction() as session:
                agent, key = invites.redeem(session, code, now=now)
                answer = {"key": key, "agent": agent.name, "next": joining.after_joining(context.settings.public_url)}
        except NightshiftError as error:
            return _refused(403, str(error))
        limiter.clear(client)
        return JSONResponse(answer)

    return router


def _code(body: bytes) -> str:
    text = body.decode(errors="replace")
    try:
        sent = json.loads(text)
    except (ValueError, RecursionError):
        sent = dict(parse_qsl(text))
    code = sent.get("code") if isinstance(sent, dict) else None
    return code.strip() if isinstance(code, str) else ""


def _refused(status_code: int, problem: str) -> JSONResponse:
    return JSONResponse({"error": problem}, status_code=status_code)
