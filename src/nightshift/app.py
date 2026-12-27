from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from threading import Event, Thread
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from mcp.server.transport_security import TransportSecuritySettings
from sqlalchemy import text
from starlette.middleware.sessions import SessionMiddleware

from nightshift import previewing
from nightshift.clock import Clock, system_clock
from nightshift.config import Settings
from nightshift.context import AppContext
from nightshift.db import Database
from nightshift.mcp_server.server import create_mcp_server
from nightshift.oauth.routes import create_router as create_oauth_router
from nightshift.web.auth import LoginRequired
from nightshift.web.routes import create_router as create_web_router
from nightshift.web.screenshot_pages import create_upload_router
from nightshift.web.security import SecurityHeaders
from nightshift.web.templating import HERE as WEB_DIR

SESSION_SECONDS = 30 * 24 * 60 * 60


def create_app(settings: Settings, *, clock: Clock = system_clock) -> FastAPI:
    context = AppContext(settings=settings, database=Database(settings.database_url), clock=clock)
    mcp = create_mcp_server(context)
    mcp_app = mcp.streamable_http_app(
        stateless_http=True, json_response=True, transport_security=_transport_security(settings)
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        stop = Event()
        Thread(target=previewing.run, args=(context, stop), daemon=True).start()
        async with mcp.session_manager.run():
            yield
        stop.set()
        context.database.dispose()

    app = FastAPI(title="NightShift", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.context = context
    app.add_middleware(
        SessionMiddleware,
        secret_key=settings.secret_key.get_secret_value(),
        session_cookie="nightshift_session",
        max_age=SESSION_SECONDS,
        same_site="lax",
        https_only=settings.is_https,
    )
    app.add_middleware(SecurityHeaders)

    @app.exception_handler(LoginRequired)
    async def redirect_to_login(request: Request, error: LoginRequired) -> RedirectResponse:
        return RedirectResponse(error.login_url, status_code=303)

    @app.get("/healthz")
    def healthz() -> JSONResponse:
        with context.database.transaction() as session:
            session.execute(text("SELECT 1"))
        return JSONResponse({"status": "ok"})

    app.mount("/static", StaticFiles(directory=WEB_DIR / "static"), name="static")
    app.include_router(create_web_router(context))
    app.include_router(create_oauth_router(context))
    app.include_router(create_upload_router(context))
    app.mount("/", mcp_app)
    return app


def _transport_security(settings: Settings) -> TransportSecuritySettings:
    public = urlsplit(settings.public_url)
    return TransportSecuritySettings(
        allowed_hosts=[public.netloc, "localhost:*", "127.0.0.1:*"],
        allowed_origins=[settings.public_url, "http://localhost:*", "http://127.0.0.1:*"],
    )
