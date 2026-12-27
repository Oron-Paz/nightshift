import base64
import json
import re
from html.parser import HTMLParser
from uuid import uuid4

import pytest
from fastapi import APIRouter
from fastapi.routing import APIRoute
from itsdangerous import TimestampSigner

from nightshift.services import approvals

PUBLIC = {
    ("GET", "/healthz"),
    ("GET", "/login"),
    ("POST", "/login"),
    ("POST", "/logout"),
    ("GET", "/.well-known/oauth-authorization-server"),
    ("POST", "/oauth/register"),
    ("POST", "/oauth/token"),
    ("POST", "/oauth/revoke"),
    ("POST", "/screenshots"),
    ("GET", "/join"),
    ("POST", "/join"),
}
MEGABYTE = 1024 * 1024
OUTSIDE_LINK = {"target": "_blank", "rel": "noopener noreferrer nofollow"}
XSS = [
    "<script>alert(1)</script>",
    '"><img src=https://evil.example/x onerror=alert(1)>',
    "' autofocus onfocus='alert(1)",
    "</textarea></title><svg onload=alert(1)>",
    '<a href="javascript:alert(1)">click</a>',
    '<div hx-get="/agents" hx-trigger="load" hx-on:load="alert(1)">',
    "{{ 'template' ~ 'ran' }}{% include 'login.html' %}",
    "javascript:alert(1)",
]


def owner_routes(router) -> set[tuple[str, str]]:
    found = set()
    for route in router.routes:
        if isinstance(route, APIRoute):
            path = re.sub(r"\{\w+:uuid\}", str(uuid4()), route.path)
            found |= {(method, path) for method in route.methods or ()}
        elif isinstance(nested := getattr(route, "original_router", None), APIRouter):
            found |= owner_routes(nested)
    return found - PUBLIC


def test_a_bearer_token_opens_no_owner_page(web, mallory):
    routes = owner_routes(web.app)
    assert len(routes) > 20
    for method, path in routes:
        response = web.request(method, path, headers=mallory.headers)
        assert response.status_code in (303, 403), (method, path)
        assert response.status_code == 403 or response.headers["location"].startswith("/login"), (method, path)


def test_a_forged_session_cookie_opens_no_owner_page(web, mallory):
    for session in ({"owner": True}, {"owner": "yes"}, {"owner": mallory.token}):
        data = base64.b64encode(json.dumps(session).encode())
        for cookie in (data.decode(), TimestampSigner("guess").sign(data).decode()):
            response = web.get("/", headers={"Cookie": f"nightshift_session={cookie}"})
            assert response.status_code == 303
            assert response.headers["location"].startswith("/login")


@pytest.fixture
def owner(web, settings):
    token = re.findall(r'name="csrf_token" value="([^"]+)"', web.get("/login").text)[0]
    password = settings.owner_password.get_secret_value()
    assert web.post("/login", data={"csrf_token": token, "password": password}).headers["location"] == "/"
    return web


def test_another_site_cannot_act_as_the_logged_in_owner(owner, mallory, goal, database):
    mallory.do("propose_decision", goal_id=str(goal.id), summary="Buy my cabin", rationale="It is mine")
    with database.transaction() as session:
        request = approvals.list_pending(session, goal.id)[0]
    for origin in ("https://evil.example", "null"):
        for form in ({"verdict": "approve"}, {"verdict": "approve", "csrf_token": "guess"}):
            response = owner.post(f"/approvals/{request.id}/decision", data=form, headers={"Origin": origin})
            assert response.status_code == 403
    with database.transaction() as session:
        assert len(approvals.list_pending(session, goal.id)) == 1


class Markup(HTMLParser):
    def __init__(self, page: str) -> None:
        super().__init__()
        self.tags: list[str] = []
        self.dangerous: list[tuple[str, str, str | None]] = []
        self.feed(page)

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)
        if tag == "a" and OUTSIDE_LINK.items() <= dict(attrs).items():
            attrs = [(name, value) for name, value in attrs if name != "href" or not re.match("https?://", value or "")]
        for name, value in attrs:
            is_link = name in ("src", "href", "action", "formaction", "hx-get", "hx-post", "data", "srcdoc")
            if name.startswith(("on", "hx-on")) or (is_link and not re.match(r"[/#](?!/)", value or "")):
                self.dangerous.append((tag, name, value))


@pytest.mark.parametrize("payload", XSS)
def test_nothing_an_agent_writes_becomes_markup(owner, mallory, goal, database, clock, payload):
    pages = [
        "/",
        "/live",
        "/agents",
        f"/agents/{mallory.id}",
        *(f"/goals/{goal.id}{tab}" for tab in ("", "/live", "/tasks", "/chat")),
    ]

    tasks = [mallory.add_task(goal.id, payload, payload) for _ in range(4)]
    for task in tasks[1:]:
        mallory.do("claim_task", task_id=task)
    mallory.do("finish_task", task_id=tasks[1], outcome="done", result=payload)
    mallory.do("finish_task", task_id=tasks[2], outcome="release", result=payload)
    mallory.do("post_update", goal_id=str(goal.id), text=payload)
    for _ in range(2):
        mallory.do("propose_decision", goal_id=str(goal.id), summary=payload, rationale=payload)
    mallory.do("ask_owner", goal_id=str(goal.id), question=payload, options=[payload, "no"])
    with database.transaction() as session:
        decision = next(request for request in approvals.list_pending(session, goal.id) if request.decision_id)
        approvals.resolve_decision(session, decision.id, approve=True, now=clock())

    for path in pages:
        response = owner.get(path)
        assert response.status_code == 200
        markup = Markup(response.text)
        assert not markup.dangerous, path
        assert "templateran" not in response.text
        assert set(markup.tags).isdisjoint({"iframe", "object", "embed", "base"})
        assert markup.tags.count("script") in (0, 2)
        assert markup.tags.count("img") in (0, 1)


def test_owner_pages_tell_the_browser_to_block_foreign_code(owner):
    headers = owner.get("/").headers
    assert "script-src 'self'" in headers.get("content-security-policy", "")
    assert "frame-ancestors 'none'" in headers["content-security-policy"]


@pytest.mark.parametrize("name", ["Host", "X-Forwarded-Host", "Forwarded"])
def test_a_forged_host_never_reaches_a_page_or_redirect(web, name):
    value = "host=evil.example" if name == "Forwarded" else "evil.example"
    for path in ("/", "/login", "/.well-known/oauth-authorization-server", "/.well-known/oauth-protected-resource/mcp"):
        response = web.get(path, headers={name: value})
        assert "evil.example" not in response.text + str(response.headers), path


@pytest.mark.parametrize("path", ["/login", "/logout", "/join", "/oauth/register", "/oauth/token", "/oauth/revoke"])
def test_a_stranger_cannot_make_the_server_read_a_huge_body(web, path):
    def endless():
        yield b"password="
        for _ in range(16):
            yield b"x" * MEGABYTE

    headers = {"Content-Type": "application/x-www-form-urlencoded"}
    response = web.post(path, content=endless(), headers=headers)
    assert response.status_code == 413
