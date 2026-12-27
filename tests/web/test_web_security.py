import re
from uuid import uuid4

import pytest
from fastapi import APIRouter, FastAPI, Request
from fastapi.responses import RedirectResponse
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from nightshift.context import AppContext
from nightshift.services import agents, approvals, goals, notes, tasks, updates
from nightshift.web.routes import create_router
from nightshift.web.security import SecurityHeaders, allow_form_redirect

JOIN = {("GET", "/join"), ("POST", "/join")}
PUBLIC = JOIN | {("GET", "/login"), ("POST", "/login"), ("POST", "/logout")}
FIELDS = {"status": "paused", "verdict": "approve", "agent_id": str(uuid4()), "version": 1, "restore": 1}
XSS = "<script>alert(1)</script>\"><img src=x onerror=alert(1)> https://evil.example '"


def web_routes(router) -> set[tuple[str, str]]:
    found = set()
    for route in router.routes:
        if isinstance(route, APIRoute):
            path = re.sub(r"\{\w+:uuid\}", str(uuid4()), route.path)
            found |= {(method, path) for method in route.methods or () if method != "HEAD"}
        else:
            nested = getattr(route, "original_router", None)
            assert isinstance(nested, APIRouter)
            found |= web_routes(nested)
    return found


@pytest.fixture
def routes(settings, database, clock) -> set[tuple[str, str]]:
    found = web_routes(create_router(AppContext(settings=settings, database=database, clock=clock)))
    assert len(found) > 35
    return found


def test_every_private_route_needs_the_owner(browser, routes):
    browser.get("/login")
    data = {**FIELDS, "csrf_token": browser.token}
    for method, path in routes - PUBLIC:
        response = browser.client.request(method, path, data=data if method == "POST" else None, follow_redirects=False)
        assert response.status_code == 303, (method, path)
        assert response.headers["location"].startswith("/login?next="), (method, path)


def test_every_post_needs_a_csrf_token(owner, routes):
    for token in ({}, {"csrf_token": "wrong"}):
        for method, path in routes - JOIN:
            if method == "POST":
                response = owner.client.post(path, data={**FIELDS, **token}, follow_redirects=False)
                assert response.status_code == 403, path
                assert "This page is out of date" in response.text


def test_agent_text_is_escaped_everywhere(owner, database, clock):
    with database.transaction() as session:
        agent, _ = agents.create(session, XSS[:60], XSS[:60], now=clock())
        goal = goals.create(
            session, title=XSS, definition_of_done=XSS, constraints=XSS, agent_ids=[agent.id], now=clock()
        )
        for outcome in (None, "done", "release"):
            task = tasks.add(session, goal.id, XSS, XSS, agent=agent, now=clock())
            tasks.claim(session, agent, task.id, now=clock())
            if outcome:
                tasks.finish(session, agent, task.id, outcome, XSS, now=clock())
        updates.post(session, agent, goal.id, XSS, now=clock())
        approvals.ask_owner(session, agent, goal.id, XSS, [XSS, "plain"], now=clock())
        approvals.propose_decision(session, agent, goal.id, XSS, XSS, now=clock())
        resolved = approvals.propose_decision(session, agent, goal.id, XSS, XSS, now=clock())
        approval = next(a for a in approvals.list_pending(session) if a.decision_id == resolved.id)
        approvals.resolve_decision(session, approval.id, approve=True, note=XSS, now=clock())

        note = notes.remember(session, agent, goal.id, XSS[:80], f"kept\n{XSS}", now=clock())
        notes.remember(session, agent, goal.id, XSS[1:80], f"kept\nnew {XSS}", note_id=note.id, version=1, now=clock())

    goal_pages = [
        f"/goals/{goal.id}{page}" for page in ("", "/live", "/tasks", "/edit", "/chat", "/chat/live", "/context")
    ]
    note_pages = [f"/context/{note.id}{page}" for page in ("", "/edit", "/history", "/history?version=1")]
    for path in ("/", "/live", "/agents", f"/agents/{agent.id}", "/context", *goal_pages, *note_pages):
        page = owner.get(path).text
        assert "script&gt;alert(1)&lt;/script&gt;" in page, path
        assert "<script>alert" not in page, path
        assert "<img src=x" not in page, path
        for link in re.findall(r"<a [^>]*evil[^>]*>", page):
            assert 'href="https://evil.example"' in link
            assert 'target="_blank" rel="noopener noreferrer nofollow"' in link
        assert not re.search(r"""\s(style|on\w+)=["']""", page), path
        for script in re.findall(r"<script[^>]*>", page):
            assert 'src="/static/' in script


def test_agent_text_is_marked_as_from_an_agent(owner, database, clock, make_agent, make_goal):
    muse, _ = make_agent("Muse")
    goal = make_goal(muse)
    with database.transaction() as session:
        updates.post(session, muse, goal.id, "Cabins cost $120.", now=clock())
    page = owner.get("/").text
    assert re.search(r"Muse</bdi><span[^>]*> \(agent\)</span>: <span[^>]*>Cabins cost \$120\.", page)


@pytest.fixture
def secured() -> TestClient:
    app = FastAPI()

    @app.get("/plain")
    def plain() -> dict[str, str]:
        return {}

    @app.get("/consent")
    def consent(request: Request, to: str) -> dict[str, str]:
        allow_form_redirect(request, to)
        return {}

    @app.get("/static/x.css")
    def asset() -> RedirectResponse:
        return RedirectResponse("/plain")

    app.add_middleware(SecurityHeaders)
    return TestClient(app)


def test_security_headers(secured):
    headers = secured.get("/plain").headers
    policy = headers["content-security-policy"]
    assert "unsafe" not in policy
    assert "default-src 'none'" in policy and "frame-ancestors 'none'" in policy
    assert policy.endswith("form-action 'self'")
    assert headers["x-content-type-options"] == "nosniff"
    assert headers["referrer-policy"] == "same-origin"
    assert headers["cache-control"] == "no-store"
    assert secured.get("/static/x.css", follow_redirects=False).headers["cache-control"] == "no-cache"


@pytest.mark.parametrize(
    ("url", "allowed"),
    [
        ("https://chatgpt.com/connector/callback?x=1", "https://chatgpt.com"),
        ("http://127.0.0.1:3118/callback", "http://127.0.0.1:3118"),
        ("http://[::1]:3118/callback", "http://[::1]:3118"),
        ("cursor://callback", "cursor:"),
    ],
)
def test_consent_page_may_redirect_only_to_its_client(secured, url, allowed):
    policy = secured.get("/consent", params={"to": url}).headers["content-security-policy"]
    assert policy.endswith(f"form-action 'self' {allowed}")
    assert secured.get("/plain").headers["content-security-policy"].endswith("form-action 'self'")


@pytest.mark.parametrize("url", ["https://a.example;script-src *", "https://a b", "javascript:alert(1)", "/x", ""])
def test_unsafe_consent_targets_are_refused(secured, url):
    with pytest.raises(ValueError, match="can't be allowed"):
        secured.get("/consent", params={"to": url})


def test_huge_forms_are_refused(owner, make_goal):
    for path in ("/login", "/goals", f"/goals/{make_goal().id}/tasks"):
        assert owner.post(path, {"title": "x" * 140_000}).status_code == 413
