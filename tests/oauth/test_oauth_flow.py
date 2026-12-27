import base64
import hashlib
import json
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from html import unescape
from urllib.parse import parse_qs, urlsplit

import itsdangerous
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from starlette.requests import Request

from nightshift.app import create_app
from nightshift.models import OAuthClient, OAuthGrant
from nightshift.oauth import routes, store
from nightshift.services import agents, goals
from nightshift.web.auth import CSRF_KEY, log_in

ISSUER = "http://testserver"
RESOURCE = f"{ISSUER}/mcp"
CALLBACK = "https://app.example/callback"
VERIFIER = "v" * 64
CHALLENGE = base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).rstrip(b"=").decode()
CSRF = "csrf-token"


@pytest.fixture
def http(settings, database, clock):
    with TestClient(create_app(settings, clock=clock), follow_redirects=False) as client:
        yield client


@pytest.fixture
def owner(http, settings):
    request = Request({"type": "http", "app": http.app, "session": {}})
    log_in(request)
    session = base64.b64encode(json.dumps(request.session | {CSRF_KEY: CSRF}).encode())
    signer = itsdangerous.TimestampSigner(settings.secret_key.get_secret_value())
    http.cookies.set("nightshift_session", signer.sign(session).decode())
    return http


@pytest.fixture
def muse(make_agent):
    return make_agent("Muse")[0]


def register(http, *, redirect_uris=(CALLBACK,), method="none", **extra):
    body = {
        "client_name": "Example App",
        "redirect_uris": list(redirect_uris),
        "token_endpoint_auth_method": method,
        **extra,
    }
    return http.post("/oauth/register", json=body)


def authorize(http, client_id, **changes):
    params = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": CALLBACK,
        "code_challenge": CHALLENGE,
        "code_challenge_method": "S256",
        "resource": RESOURCE,
        "state": "opaque state",
    } | changes
    return http.get("/oauth/authorize", params={key: value for key, value in params.items() if value is not None})


def request_token(page):
    match = re.search(r'name="request_token" value="([^"]+)"', page.text)
    assert match, page.text
    return match[1]


def answer(http, token, agent=None, *, action="approve", csrf=CSRF):
    form = {"csrf_token": csrf, "request_token": token, "action": action, "agent_id": str(agent.id) if agent else ""}
    return http.post("/oauth/authorize", data=form)


def query_of(response):
    assert response.status_code == 303, response.text
    return {key: values[0] for key, values in parse_qs(urlsplit(response.headers["location"]).query).items()}


def obtain_code(http, client_id, agent, **changes):
    return query_of(answer(http, request_token(authorize(http, client_id, **changes)), agent))["code"]


def exchange(http, client_id, code, **changes):
    form = {
        "grant_type": "authorization_code",
        "client_id": client_id,
        "code": code,
        "code_verifier": VERIFIER,
        "redirect_uri": CALLBACK,
        "resource": RESOURCE,
    } | changes
    return http.post("/oauth/token", data={key: value for key, value in form.items() if value is not None})


def refresh(http, client_id, token):
    return http.post(
        "/oauth/token", data={"grant_type": "refresh_token", "client_id": client_id, "refresh_token": token}
    )


def connect(http, agent):
    client_id = register(http).json()["client_id"]
    return client_id, exchange(http, client_id, obtain_code(http, client_id, agent)).json()


def agent_of(database, clock, token, *, resource=RESOURCE):
    with database.transaction() as session:
        agent = store.agent_for_access_token(session, token, now=clock(), resource=resource)
        return agent.name if agent else None


def assert_invalid_grant(response):
    assert response.status_code == 400
    assert response.json()["error"] == "invalid_grant"


def test_metadata_describes_the_server(http):
    metadata = http.get("/.well-known/oauth-authorization-server").json()
    assert metadata["issuer"] == ISSUER
    assert metadata["code_challenge_methods_supported"] == ["S256"]
    assert metadata["authorization_response_iss_parameter_supported"] is True
    assert "none" in metadata["token_endpoint_auth_methods_supported"]
    for name in ("authorization", "token", "registration", "revocation"):
        assert metadata[f"{name}_endpoint"].startswith(f"{ISSUER}/oauth/")


def test_full_flow_gives_the_chosen_agent(owner, database, clock, make_agent):
    make_agent("Grok")
    muse, _ = make_agent("Muse")
    client_id = register(owner).json()["client_id"]
    page = authorize(owner, client_id)
    assert page.status_code == 200
    assert "Example App" in page.text and "app.example" in page.text
    assert page.headers["x-frame-options"] == "DENY"
    assert "frame-ancestors 'none'" in page.headers["content-security-policy"]

    approved = answer(owner, request_token(page), muse)
    assert approved.headers["location"].startswith(f"{CALLBACK}?")
    result = query_of(approved)
    assert result["state"] == "opaque state"
    assert result["iss"] == ISSUER

    response = exchange(owner, client_id, result["code"])
    tokens = response.json()
    assert response.headers["cache-control"] == "no-store"
    assert tokens["token_type"] == "Bearer" and tokens["expires_in"] == 3600
    assert agent_of(database, clock, tokens["access_token"]) == "Muse"
    assert agent_of(database, clock, tokens["refresh_token"]) is None


def test_only_hashes_are_stored(owner, database, muse):
    registered = register(owner, method="client_secret_post").json()
    code = obtain_code(owner, registered["client_id"], muse)
    tokens = exchange(owner, registered["client_id"], code, client_secret=registered["client_secret"]).json()
    with database.transaction() as session:
        rows = [*session.scalars(select(OAuthGrant)), *session.scalars(select(OAuthClient))]
        stored = repr([{column.name: getattr(row, column.name) for column in row.__table__.columns} for row in rows])
    for secret in (registered["client_secret"], code, tokens["access_token"], tokens["refresh_token"]):
        assert secret not in stored


def test_access_token_expires(owner, database, clock, muse):
    _, tokens = connect(owner, muse)
    clock.advance(minutes=59)
    assert agent_of(database, clock, tokens["access_token"]) == "Muse"
    clock.advance(minutes=1)
    assert agent_of(database, clock, tokens["access_token"]) is None


def test_token_is_bound_to_its_resource(owner, database, clock, muse):
    _, tokens = connect(owner, muse)
    assert agent_of(database, clock, tokens["access_token"], resource="https://other.example/mcp") is None


def test_wrong_resource_is_refused(owner, muse):
    client_id = register(owner).json()["client_id"]
    assert authorize(owner, client_id, resource="https://other.example/mcp").status_code == 400
    code = obtain_code(owner, client_id, muse)
    response = exchange(owner, client_id, code, resource="https://other.example/mcp")
    assert response.json()["error"] == "invalid_target"


@pytest.mark.parametrize("verifier", ["w" * 64, "short", None])
def test_wrong_verifier_is_refused(owner, muse, verifier):
    client_id = register(owner).json()["client_id"]
    response = exchange(owner, client_id, obtain_code(owner, client_id, muse), code_verifier=verifier)
    assert response.status_code == 400
    assert "access_token" not in response.json()


@pytest.mark.parametrize(
    "changes",
    [
        {"code_challenge": None},
        {"code_challenge_method": "plain"},
        {"code_challenge_method": None},
        {"code_challenge": "short"},
        {"response_type": "token"},
    ],
)
def test_weak_authorization_requests_are_refused(owner, changes):
    response = authorize(owner, register(owner).json()["client_id"], **changes)
    assert response.status_code == 400
    assert "location" not in response.headers


def test_code_replay_revokes_the_tokens(owner, database, clock, muse):
    client_id = register(owner).json()["client_id"]
    code = obtain_code(owner, client_id, muse)
    tokens = exchange(owner, client_id, code).json()
    assert_invalid_grant(exchange(owner, client_id, code))
    assert agent_of(database, clock, tokens["access_token"]) is None
    assert_invalid_grant(refresh(owner, client_id, tokens["refresh_token"]))


def test_code_expires(owner, clock, muse):
    client_id = register(owner).json()["client_id"]
    code = obtain_code(owner, client_id, muse)
    clock.advance(minutes=5)
    assert_invalid_grant(exchange(owner, client_id, code))


def test_code_belongs_to_one_client_and_redirect(owner, muse):
    client_id, other = (register(owner).json()["client_id"] for _ in range(2))
    code = obtain_code(owner, client_id, muse)
    assert_invalid_grant(exchange(owner, other, code))
    assert_invalid_grant(exchange(owner, client_id, code, redirect_uri="https://app.example/other"))
    assert exchange(owner, client_id, code).status_code == 200


@pytest.mark.parametrize(
    "redirect_uri",
    [
        "https://evil.example/callback",
        "https://app.example/callback/",
        "https://app.example/callback?next=https://evil.example",
        "https://app.example.evil.example/callback",
        "https://app.example@evil.example/callback",
        "https://app.example:8443/callback",
        "http://app.example/callback",
        "//evil.example",
        "javascript:alert(1)",
        "",
        None,
    ],
)
def test_unregistered_redirects_never_leave_the_site(owner, redirect_uri):
    response = authorize(owner, register(owner).json()["client_id"], redirect_uri=redirect_uri)
    assert response.status_code == 400
    assert "location" not in response.headers


def test_errors_only_redirect_to_apps_the_owner_approved(owner, muse):
    client_id = register(owner).json()["client_id"]
    assert authorize(owner, client_id, response_type="token").status_code == 400
    obtain_code(owner, client_id, muse)
    result = query_of(authorize(owner, client_id, response_type="token"))
    assert result == {"error": "unsupported_response_type", "iss": ISSUER, "state": "opaque state"}


def test_repeated_parameters_are_refused(owner):
    client_id = register(owner).json()["client_id"]
    assert owner.get(f"/oauth/authorize?client_id={client_id}&client_id=other").status_code == 400
    assert owner.post("/oauth/token", content="grant_type=a&grant_type=b").json()["error"] == "invalid_request"


def test_loopback_redirect_may_use_any_port(owner, muse):
    client_id = register(owner, redirect_uris=["http://localhost/callback"]).json()["client_id"]
    page = authorize(owner, client_id, redirect_uri="http://localhost:3118/callback")
    assert "computer you're using" in unescape(page.text)
    approved = answer(owner, request_token(page), muse)
    assert approved.headers["location"].startswith("http://localhost:3118/callback?code=")
    assert authorize(owner, client_id, redirect_uri="http://localhost:3118/other").status_code == 400
    assert authorize(owner, client_id, redirect_uri="http://127.0.0.1:3118/callback").status_code == 400


def test_refresh_rotates(owner, database, clock, muse):
    client_id, first = connect(owner, muse)
    clock.advance(hours=2)
    second = refresh(owner, client_id, first["refresh_token"]).json()
    assert second["refresh_token"] != first["refresh_token"]
    assert agent_of(database, clock, first["access_token"]) is None
    assert agent_of(database, clock, second["access_token"]) == "Muse"
    clock.advance(days=30)
    assert_invalid_grant(refresh(owner, client_id, second["refresh_token"]))


def test_refresh_reuse_revokes_the_family(owner, database, clock, muse):
    client_id, first = connect(owner, muse)
    second = refresh(owner, client_id, first["refresh_token"]).json()
    clock.advance(seconds=61)
    assert_invalid_grant(refresh(owner, client_id, first["refresh_token"]))
    assert agent_of(database, clock, second["access_token"]) is None
    assert_invalid_grant(refresh(owner, client_id, second["refresh_token"]))


def test_a_refresh_whose_answer_was_lost_can_be_repeated(owner, database, clock, muse):
    client_id, first = connect(owner, muse)
    lost = refresh(owner, client_id, first["refresh_token"]).json()
    clock.advance(seconds=30)
    second = refresh(owner, client_id, first["refresh_token"]).json()
    assert agent_of(database, clock, second["access_token"]) == "Muse"
    assert agent_of(database, clock, lost["access_token"]) is None
    assert refresh(owner, client_id, second["refresh_token"]).status_code == 200


def test_an_old_refresh_token_is_refused_once_the_new_one_was_used(owner, database, clock, muse):
    client_id, first = connect(owner, muse)
    second = refresh(owner, client_id, first["refresh_token"]).json()
    third = refresh(owner, client_id, second["refresh_token"]).json()
    assert_invalid_grant(refresh(owner, client_id, first["refresh_token"]))
    assert agent_of(database, clock, third["access_token"]) is None


def test_concurrent_refreshes_leave_one_live_connection(owner, database, clock, muse):
    client_id, tokens = connect(owner, muse)
    with ThreadPoolExecutor(4) as pool:
        responses = list(pool.map(lambda _: refresh(owner, client_id, tokens["refresh_token"]), range(4)))
    assert [response.status_code for response in responses] == [200] * 4
    live = [agent_of(database, clock, response.json()["access_token"]) for response in responses]
    assert sorted(live, key=str) == ["Muse", None, None, None]


def test_revoked_agent_loses_access_at_once(owner, database, clock, muse):
    client_id, tokens = connect(owner, muse)
    pending_code = obtain_code(owner, client_id, muse)
    with database.transaction() as session:
        agents.revoke(session, muse.id, now=clock())
    assert agent_of(database, clock, tokens["access_token"]) is None
    assert_invalid_grant(refresh(owner, client_id, tokens["refresh_token"]))
    assert_invalid_grant(exchange(owner, client_id, pending_code))


def test_revoked_agent_cannot_be_chosen(owner, database, clock, muse):
    client_id = register(owner).json()["client_id"]
    token = request_token(authorize(owner, client_id))
    with database.transaction() as session:
        agents.revoke(session, muse.id, now=clock())
    assert "Muse" not in authorize(owner, client_id).text
    assert answer(owner, token, muse).status_code == 400


def test_owner_must_be_signed_in(http, muse):
    client_id = register(http).json()["client_id"]
    response = authorize(http, client_id)
    location = urlsplit(response.headers["location"])
    assert response.status_code == 303 and location.path == "/login"
    assert parse_qs(location.query)["next"][0].startswith("/oauth/authorize?")
    assert urlsplit(answer(http, "anything", muse).headers["location"]).path == "/login"


def test_consent_needs_csrf_and_post(owner, database, muse):
    token = request_token(authorize(owner, register(owner).json()["client_id"]))
    assert answer(owner, token, muse, csrf="wrong").status_code == 403
    query = {"request_token": token, "action": "approve", "agent_id": str(muse.id), "csrf_token": CSRF}
    assert owner.get("/oauth/authorize", params=query).status_code == 400
    with database.transaction() as session:
        assert session.scalars(select(OAuthGrant.kind)).all() == [store.GrantKind.REQUEST]


def test_consent_is_answered_once_and_expires(owner, clock, muse):
    client_id = register(owner).json()["client_id"]
    token = request_token(authorize(owner, client_id))
    denied = query_of(answer(owner, token, action="deny"))
    assert denied == {"error": "access_denied", "iss": ISSUER, "state": "opaque state"}
    assert answer(owner, token, muse).status_code == 400
    late = request_token(authorize(owner, client_id))
    clock.advance(minutes=10)
    assert answer(owner, late, muse).status_code == 400


def test_client_name_is_escaped(owner):
    name = "<script>alert(1)</script>\u202e"
    page = authorize(owner, register(owner, client_name=name).json()["client_id"])
    assert "<script>alert(1)" not in page.text and "\u202e" not in page.text


@pytest.mark.parametrize("method", ["client_secret_basic", "client_secret_post"])
def test_confidential_client_needs_its_secret(owner, muse, method):
    registered = register(owner, method=method).json()
    client_id, secret = registered["client_id"], registered["client_secret"]
    code = obtain_code(owner, client_id, muse)
    assert exchange(owner, client_id, code).status_code == 401
    assert exchange(owner, client_id, code, client_secret="wrong").status_code == 401
    if method == "client_secret_post":
        assert exchange(owner, client_id, code, client_secret=secret).status_code == 200
        return
    form = {"grant_type": "authorization_code", "code": code, "code_verifier": VERIFIER, "redirect_uri": CALLBACK}
    refused = owner.post("/oauth/token", data=form, auth=(client_id, "wrong"))
    assert refused.status_code == 401 and refused.headers["www-authenticate"].startswith("Basic")
    assert owner.post("/oauth/token", data=form, auth=(client_id, secret)).status_code == 200


def test_revocation(owner, database, clock, muse):
    client_id, tokens = connect(owner, muse)
    other = register(owner).json()["client_id"]
    form = {"token": tokens["refresh_token"]}
    assert owner.post("/oauth/revoke", data=form | {"client_id": other}).status_code == 200
    assert agent_of(database, clock, tokens["access_token"]) == "Muse"
    assert owner.post("/oauth/revoke", data=form | {"client_id": client_id}).status_code == 200
    assert agent_of(database, clock, tokens["access_token"]) is None
    assert owner.post("/oauth/revoke", data=form | {"client_id": client_id}).status_code == 200


@pytest.mark.parametrize(
    "redirect_uri",
    [
        "http://app.example/callback",
        "javascript:alert(1)",
        "myapp://callback",
        "https://app.example/#fragment",
        "https://user@app.example/",
        "https://app.example\\@evil.example/",
        "https://app.example:port/",
        "https://app.example:/",
        "https://app.example;evil/",
        "https://",
    ],
)
def test_unsafe_redirect_uris_cannot_be_registered(http, redirect_uri):
    response = register(http, redirect_uris=[redirect_uri])
    assert response.status_code == 400
    assert response.json()["error"] == "invalid_redirect_uri"


def test_bad_registrations_are_refused(http):
    assert register(http, redirect_uris=[]).status_code == 400
    assert register(http, method="private_key_jwt").status_code == 400
    assert http.post("/oauth/register", content=b"not json").status_code == 400
    assert http.post("/oauth/register", content=b"x" * 40_000).status_code == 413


def test_unused_registrations_are_bounded(owner, database, clock, muse, monkeypatch):
    monkeypatch.setattr(store, "MAX_UNUSED_CLIENTS", 3)
    used, _ = connect(owner, muse)
    for _ in range(3):
        assert register(owner).status_code == 201
    assert register(owner).status_code == 429
    clock.advance(minutes=61)
    assert register(owner).status_code == 201
    clock.current += store.UNUSED_CLIENT_LIFETIME + timedelta(minutes=1)
    assert register(owner).status_code == 201
    with database.transaction() as session:
        remaining = set(session.scalars(select(OAuthClient.client_id)))
    assert used in remaining and len(remaining) == 2


def test_one_stranger_cannot_use_up_all_registrations(settings, database, clock):
    app = create_app(settings, clock=clock)
    with TestClient(app, client=("203.0.113.9", 1)) as stranger:
        answers = [register(stranger).status_code for _ in range(store.MAX_UNUSED_CLIENTS + 1)]
    assert answers.count(201) == routes.REGISTRATIONS_PER_HOUR
    assert register(TestClient(app, client=("192.0.2.7", 1))).status_code == 201


def test_metadata_document_client(owner, database, clock, muse, monkeypatch):
    url = "https://app.example/client.json"
    data = {"client_name": "Hosted App", "redirect_uris": [CALLBACK], "token_endpoint_auth_method": "none"}

    async def fetch(requested):
        assert requested == url
        return data

    monkeypatch.setattr(routes, "fetch_client", fetch)
    for _ in range(2):
        page = authorize(owner, url)
        assert "Hosted App" in page.text
        code = query_of(answer(owner, request_token(page), muse))["code"]
        tokens = exchange(owner, url, code).json()
        assert agent_of(database, clock, tokens["access_token"]) == "Muse"


def test_strangers_cannot_trigger_a_document_fetch(http, monkeypatch):
    async def fetch(requested):
        raise AssertionError("fetched")

    monkeypatch.setattr(routes, "fetch_client", fetch)
    assert authorize(http, "https://app.example/client.json").status_code == 303


def approve_new(http, page, name="", goal_ids=()):
    form = {"csrf_token": CSRF, "request_token": request_token(page), "action": "approve", "agent_id": "new"}
    return http.post("/oauth/authorize", data=form | {"new_name": name, "goal_ids": [str(goal) for goal in goal_ids]})


def test_signing_in_can_create_the_agent_and_put_it_on_a_goal(owner, database, clock, make_goal):
    goal = make_goal()
    callback = "https://claude.ai/api/mcp/auth_callback"
    client_id = register(owner, redirect_uris=[callback], client_name="Totally Grok").json()["client_id"]
    page = authorize(owner, client_id, redirect_uri=callback)
    assert re.search(r'value="new" required checked', page.text) and 'value="Claude"' in page.text
    code = query_of(approve_new(owner, page, goal_ids=[goal.id]))["code"]
    tokens = exchange(owner, client_id, code, redirect_uri=callback).json()
    assert agent_of(database, clock, tokens["access_token"]) == "Claude"
    with database.transaction() as session:
        claude = goals.members(session, goal.id)[0]
        assert (claude.name, claude.kind) == ("Claude", "Claude Duet")
    again = authorize(owner, client_id, redirect_uri=callback).text
    assert re.search(rf'value="{claude.id}" required checked', again) and 'value="Claude 2"' in again


def test_an_unknown_app_gets_no_suggestion(owner, muse):
    page = authorize(owner, register(owner, client_name="Claude").json()["client_id"]).text
    assert "checked" not in page
    assert 'name="new_name" aria-label="Name for the new agent" value=""' in page


def test_the_agent_being_connected_is_chosen_until_it_connects(owner, database, clock, make_agent):
    make_agent("Grok")
    muse, _ = make_agent("Muse")
    client_id = register(owner).json()["client_id"]
    owner.get(f"/agents/{muse.id}")
    assert re.findall(r'value="([^"]+)" required checked', authorize(owner, client_id).text) == [str(muse.id)]
    with database.transaction() as session:
        agents.mark_seen(agents.get(session, muse.id), now=clock())
    assert "checked" not in authorize(owner, client_id).text


def test_a_refused_new_agent_leaves_nothing_behind(owner, database, muse):
    page = authorize(owner, register(owner).json()["client_id"])
    assert approve_new(owner, page, "Muse").status_code == 400
    assert approve_new(owner, page, "").status_code == 400
    with database.transaction() as session:
        assert [agent.name for agent in agents.list_all(session)] == ["Muse"]
    assert "code" in query_of(approve_new(owner, page, "Helper"))
    assert approve_new(owner, page, "Another").status_code == 400
    with database.transaction() as session:
        assert {agent.name for agent in agents.list_all(session)} == {"Muse", "Helper"}


def test_a_new_agent_needs_the_owner_and_csrf(http, owner, database):
    page = authorize(owner, register(owner).json()["client_id"])
    form = {"request_token": request_token(page), "action": "approve", "agent_id": "new", "new_name": "Evil"}
    assert owner.post("/oauth/authorize", data=form | {"csrf_token": "guess"}).status_code == 403
    owner.cookies.clear()
    assert owner.post("/oauth/authorize", data=form).headers["location"].startswith("/login")
    with database.transaction() as session:
        assert agents.list_all(session) == []
