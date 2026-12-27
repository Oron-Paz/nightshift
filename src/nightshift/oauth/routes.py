import base64
import binascii
import hmac
import re
import secrets
from datetime import timedelta
from typing import Annotated, Any
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit
from uuid import UUID

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from nightshift.context import AppContext
from nightshift.errors import Invalid, NightshiftError
from nightshift.models import Agent, GoalStatus
from nightshift.oauth import store
from nightshift.oauth.clients import (
    LOOPBACK_HOSTS,
    SECRET_METHODS,
    InvalidRedirectUri,
    parse_registration,
    redirect_host,
    redirect_uri_matches,
)
from nightshift.oauth.documents import fetch_client, is_document_url
from nightshift.services import agents, goals
from nightshift.web.agent_pages import CONNECTING_KEY
from nightshift.web.attempt_limiter import AttemptLimiter
from nightshift.web.auth import CsrfProtected, OwnerOnly
from nightshift.web.connecting import OTHER, Kind, kind_at
from nightshift.web.forms import PageRoute
from nightshift.web.security import allow_form_redirect
from nightshift.web.templating import render

MAX_BODY_BYTES = 32 * 1024
CODE_CHALLENGE = re.compile(r"[A-Za-z0-9_-]{43}")
CODE_VERIFIER = re.compile(r"[A-Za-z0-9._~-]{43,128}")
REGISTRATIONS_PER_HOUR = 20
NEW = "new"
GRANT_TYPES = ["authorization_code", "refresh_token"]
NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}


class OAuthError(Exception):
    def __init__(self, code: str, description: str) -> None:
        self.code = code
        self.description = description


async def limited_body(request: Request) -> bytes:
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_BODY_BYTES:
            raise HTTPException(413, "The request is too large.")
    return bytes(body)


LimitedBody = Depends(limited_body)


def create_router(context: AppContext) -> APIRouter:
    router = APIRouter()
    pages = APIRouter(route_class=PageRoute, dependencies=[OwnerOnly, CsrfProtected])
    settings = context.settings
    issuer = settings.public_url
    registrations = AttemptLimiter(REGISTRATIONS_PER_HOUR, timedelta(hours=1))

    @router.get("/.well-known/oauth-authorization-server")
    def metadata() -> dict[str, Any]:
        methods = ["client_secret_post", "client_secret_basic", "none"]
        return {
            "issuer": issuer,
            "authorization_endpoint": f"{issuer}/oauth/authorize",
            "token_endpoint": f"{issuer}/oauth/token",
            "registration_endpoint": f"{issuer}/oauth/register",
            "revocation_endpoint": f"{issuer}/oauth/revoke",
            "response_types_supported": ["code"],
            "response_modes_supported": ["query"],
            "grant_types_supported": GRANT_TYPES,
            "token_endpoint_auth_methods_supported": methods,
            "revocation_endpoint_auth_methods_supported": methods,
            "code_challenge_methods_supported": ["S256"],
            "authorization_response_iss_parameter_supported": True,
            "client_id_metadata_document_supported": True,
        }

    @router.post("/oauth/register")
    def register(request: Request, body: bytes = LimitedBody) -> JSONResponse:
        try:
            data = parse_registration(body)
        except InvalidRedirectUri as error:
            return _error("invalid_redirect_uri", str(error))
        except Invalid as error:
            return _error("invalid_client_metadata", str(error))
        now = context.now()
        client_address = request.client.host if request.client else "unknown"
        if minutes := registrations.start_attempt(client_address, now=now):
            return _too_many_registrations(minutes)
        secret = secrets.token_urlsafe(32) if data["token_endpoint_auth_method"] in SECRET_METHODS else None
        stored = data | {"secret_hash": agents.hash_secret(secret)} if secret else data
        with context.database.transaction() as session:
            client = store.register_client(session, stored, now=now)
        if client is None:
            return _too_many_registrations(60)
        content = data | {
            "client_id": client.client_id,
            "client_id_issued_at": int(now.timestamp()),
            "grant_types": GRANT_TYPES,
            "response_types": ["code"],
        }
        if secret:
            content |= {"client_secret": secret, "client_secret_expires_at": 0}
        return JSONResponse(content, status_code=201, headers=NO_STORE)

    @pages.get("/oauth/authorize")
    async def authorize(request: Request) -> Response:
        try:
            params = _unique(request.query_params.multi_items())
            client_id = params.get("client_id", "")
            if is_document_url(client_id):
                data = await fetch_client(client_id)
                await run_in_threadpool(remember_client, client_id, data)
            return await run_in_threadpool(show_consent, request, client_id, params)
        except OAuthError as error:
            return _page(request, status_code=400, error=error.description)
        except NightshiftError as error:
            return _page(request, status_code=400, error=str(error))

    def remember_client(client_id: str, data: dict[str, Any]) -> None:
        with context.database.transaction() as session:
            store.remember_client(session, client_id, data, now=context.now())

    def show_consent(request: Request, client_id: str, params: dict[str, str]) -> Response:
        now = context.now()
        with context.database.transaction() as session:
            client = store.find_client(session, client_id)
            if client is None:
                raise Invalid("NightShift doesn't know this app. Remove the connection in the app and add it again.")
            redirect_uri = params.get("redirect_uri", "")
            if not redirect_uri_matches(client.data["redirect_uris"], redirect_uri):
                raise Invalid("This request would send you to an address the app didn't register, so it was stopped.")
            try:
                data = _authorization_data(params)
            except OAuthError as error:
                if not store.is_approved(client):
                    raise
                return redirect(redirect_uri, params.get("state"), error=error.code)
            token = store.start_request(session, client_id, data, now=now)
            active = [agent for agent in agents.list_all(session) if agent.revoked_at is None]
            kind = kind_at(redirect_host(redirect_uri))
            suggested = agents.free_name(session, kind.nickname)
            open_goals = [goal for goal in goals.list_all(session) if goal.status == GoalStatus.ACTIVE]
        allow_form_redirect(request, redirect_uri)
        host = redirect_host(redirect_uri)
        return _page(
            request,
            client_name=client.data["client_name"],
            document_host=urlsplit(client_id).hostname if is_document_url(client_id) else None,
            redirect_host=host,
            is_loopback=host in LOOPBACK_HOSTS,
            agents=active,
            goals=open_goals,
            kind=kind,
            suggested=suggested,
            chosen=_expected_agent(active, kind, request.session.get(CONNECTING_KEY)),
            request_token=token,
        )

    def _authorization_data(params: dict[str, str]) -> dict[str, Any]:
        if params.get("response_type") != "code":
            raise OAuthError("unsupported_response_type", "The app asked for a response type NightShift doesn't use.")
        challenge = params.get("code_challenge", "")
        if params.get("code_challenge_method") != "S256" or not CODE_CHALLENGE.fullmatch(challenge):
            raise OAuthError("invalid_request", "The app didn't send a valid S256 PKCE challenge.")
        if params.get("resource", settings.mcp_url) != settings.mcp_url:
            raise OAuthError(
                "invalid_target", f"The app asked for a different server. Use {settings.mcp_url} in the app."
            )
        return {
            "redirect_uri": params["redirect_uri"],
            "state": params.get("state"),
            "code_challenge": challenge,
            "resource": settings.mcp_url,
        }

    @pages.post("/oauth/authorize")
    def answer(
        request: Request,
        request_token: str = Form(),
        action: str = Form(),
        agent_id: str = Form(""),
        new_name: str = Form(""),
        goal_ids: Annotated[list[UUID] | None, Form()] = None,
    ) -> Response:
        now = context.now()
        try:
            with context.database.transaction() as session:
                if action != "approve":
                    data = store.deny_request(session, request_token, now=now)
                    return redirect(data["redirect_uri"], data["state"], error="access_denied")
                chosen = new_agent(session, request_token, new_name) if agent_id == NEW else _agent_id(agent_id)
                for goal_id in sorted(goal_ids or []):
                    goals.add_agent(session, goal_id, chosen, now=now)
                data, code = store.approve_request(session, request_token, chosen, now=now)
        except NightshiftError as error:
            return _page(request, status_code=400, error=str(error))
        return redirect(data["redirect_uri"], data["state"], code=code)

    def new_agent(session: Session, request_token: str, name: str) -> UUID:
        now = context.now()
        kind = kind_at(redirect_host(store.requested_redirect(session, request_token, now=now)))
        agent, _ = agents.create(session, name if name.strip() else kind.nickname, kind.name, now=now)
        return agent.id

    def redirect(redirect_uri: str, state: str | None, **result: str) -> RedirectResponse:
        values = result | {"iss": issuer} | ({} if state is None else {"state": state})
        separator = "&" if "?" in redirect_uri else "?"
        return RedirectResponse(f"{redirect_uri}{separator}{urlencode(values)}", status_code=303)

    @router.post("/oauth/token")
    def token(request: Request, body: bytes = LimitedBody) -> JSONResponse:
        try:
            form = _parse_form(body)
            with context.database.transaction() as session:
                client_id = _authenticate(session, request, form)
                tokens = grant_tokens(session, client_id, form)
        except OAuthError as error:
            return _token_error(request, error)
        if tokens is None:
            return _error("invalid_grant", "The code or refresh token isn't valid. Connect the app again.")
        content = {
            "access_token": tokens.access_token,
            "token_type": "Bearer",
            "expires_in": int(store.ACCESS_LIFETIME.total_seconds()),
            "refresh_token": tokens.refresh_token,
        }
        return JSONResponse(content, headers=NO_STORE)

    def grant_tokens(session: Session, client_id: str, form: dict[str, str]) -> store.Tokens | None:
        resource = settings.mcp_url
        if form.get("resource", resource) != resource:
            raise OAuthError("invalid_target", "This server only issues tokens for its own MCP address.")
        match form.get("grant_type"):
            case "authorization_code":
                verifier = _required(form, "code_verifier")
                if not CODE_VERIFIER.fullmatch(verifier):
                    raise OAuthError("invalid_request", "code_verifier isn't valid.")
                return store.redeem_code(
                    session,
                    _required(form, "code"),
                    client_id=client_id,
                    verifier=verifier,
                    redirect_uri=form.get("redirect_uri"),
                    resource=resource,
                    now=context.now(),
                )
            case "refresh_token":
                return store.refresh(
                    session,
                    _required(form, "refresh_token"),
                    client_id=client_id,
                    resource=resource,
                    now=context.now(),
                )
            case None:
                raise OAuthError("invalid_request", "grant_type is required.")
            case _:
                raise OAuthError("unsupported_grant_type", "Use authorization_code or refresh_token.")

    @router.post("/oauth/revoke")
    def revoke(request: Request, body: bytes = LimitedBody) -> Response:
        try:
            form = _parse_form(body)
            with context.database.transaction() as session:
                client_id = _authenticate(session, request, form)
                store.revoke_token(session, _required(form, "token"), client_id=client_id)
        except OAuthError as error:
            return _token_error(request, error)
        return Response(headers=NO_STORE)

    router.include_router(pages)
    return router


def _authenticate(session: Session, request: Request, form: dict[str, str]) -> str:
    client_id, secret = form.get("client_id", ""), form.get("client_secret", "")
    basic = _basic_credentials(request)
    if basic:
        if client_id not in ("", basic[0]):
            raise OAuthError("invalid_client", "The two client IDs don't match.")
        client_id, secret = basic
    client = store.find_client(session, client_id)
    if client is None:
        raise OAuthError("invalid_client", "Unknown client. Register again.")
    expected = client.data.get("secret_hash")
    if expected and not hmac.compare_digest(agents.hash_secret(secret), expected):
        raise OAuthError("invalid_client", "The client secret is wrong.")
    return client.client_id


def _basic_credentials(request: Request) -> tuple[str, str] | None:
    scheme, _, encoded = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "basic":
        return None
    try:
        client_id, _, secret = base64.b64decode(encoded, validate=True).decode().partition(":")
    except (binascii.Error, UnicodeDecodeError):
        raise OAuthError("invalid_client", "The Authorization header isn't valid.") from None
    return unquote(client_id), unquote(secret)


def _parse_form(body: bytes) -> dict[str, str]:
    try:
        return _unique(parse_qsl(body.decode()))
    except ValueError:
        raise OAuthError("invalid_request", "The request body isn't a valid form.") from None


def _unique(pairs: list[tuple[str, str]]) -> dict[str, str]:
    values = dict(pairs)
    if len(values) != len(pairs) or any("\x00" in value for value in values.values()):
        raise OAuthError("invalid_request", "The request repeats a parameter or contains an invalid character.")
    return values


def _required(form: dict[str, str], name: str) -> str:
    if not form.get(name):
        raise OAuthError("invalid_request", f"{name} is required.")
    return form[name]


def _expected_agent(active: list[Agent], kind: Kind, connecting: str | None) -> str:
    """The unconnected agent whose page the owner opened last, or the only one of this kind. Otherwise a new one."""
    fitting = [agent for agent in active if kind is OTHER or agent.kind == kind.name]
    if any(str(agent.id) == connecting and agent.last_seen_at is None for agent in fitting):
        return str(connecting)
    if kind is OTHER:
        return "" if active else NEW
    return str(fitting[0].id) if len(fitting) == 1 else NEW


def _agent_id(value: str) -> UUID:
    try:
        return UUID(value)
    except ValueError:
        raise Invalid("Choose an agent. Go back and pick one from the list.") from None


def _token_error(request: Request, error: OAuthError) -> JSONResponse:
    if error.code != "invalid_client":
        return _error(error.code, error.description)
    response = _error(error.code, error.description, 401)
    if "authorization" in request.headers:
        response.headers["WWW-Authenticate"] = 'Basic realm="nightshift"'
    return response


def _too_many_registrations(minutes: int) -> JSONResponse:
    response = _error("temporarily_unavailable", f"Too many unused registrations. Try again in {minutes} min.", 429)
    response.headers["Retry-After"] = str(minutes * 60)
    return response


def _error(code: str, description: str, status_code: int = 400) -> JSONResponse:
    return JSONResponse({"error": code, "error_description": description}, status_code=status_code, headers=NO_STORE)


def _page(request: Request, *, status_code: int = 200, **values: Any) -> HTMLResponse:
    return render(request, "consent.html", status_code=status_code, **values)
