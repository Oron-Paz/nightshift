import base64
import hashlib
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

import anyio
import httpx2
import pytest
from fastapi.testclient import TestClient
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from pydantic import SecretStr
from sqlalchemy import select

from nightshift import brief, limits, waking
from nightshift.app import create_app
from nightshift.models import Approval, ApprovalStatus, DecisionPolicy, Event, EventType, GoalStatus, Task
from nightshift.oauth import store
from nightshift.services import agents, approvals, goals, tasks, wakeups

TOOLS = {
    "get_brief",
    "read_notes",
    "save_memory",
    "post_update",
    "add_task",
    "claim_task",
    "show_progress",
    "finish_task",
    "propose_decision",
    "ask_owner",
    "wait_for_news",
}
READING_TOOLS = {"get_brief", "read_notes", "wait_for_news"}
WRITING_TOOLS = TOOLS - READING_TOOLS - {"show_progress"}


@dataclass
class Reply:
    text: str
    is_error: bool


class Api:
    def __init__(self, http: TestClient) -> None:
        self.http = http

    def post(self, token: str | None, method: str, params: dict[str, Any]) -> httpx2.Response:
        headers = {"Accept": "application/json, text/event-stream"}
        if token is not None:
            headers["Authorization"] = f"Bearer {token}"
        body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        return self.http.post("/mcp", headers=headers, json=body)

    def call(self, token: str, tool: str, **arguments: Any) -> Reply:
        response = self.post(token, "tools/call", {"name": tool, "arguments": arguments})
        assert response.status_code == 200, response.text
        result = response.json()["result"]
        return Reply(result["content"][0]["text"], result.get("isError", False))

    def ok(self, token: str, tool: str, **arguments: Any) -> str:
        reply = self.call(token, tool, **arguments)
        assert not reply.is_error, reply.text
        return reply.text

    def error(self, token: str, tool: str, **arguments: Any) -> str:
        reply = self.call(token, tool, **arguments)
        assert reply.is_error, reply.text
        return reply.text


@pytest.fixture
def api(settings, database, clock) -> Iterator[Api]:
    with TestClient(create_app(settings, clock=clock)) as http:
        yield Api(http)


@pytest.fixture
def add_task(database, clock) -> Callable[..., Task]:
    def add(goal, title="Find lodging", details="", agent=None) -> Task:
        with database.transaction() as session:
            return tasks.add(session, goal.id, title, details, agent=agent, now=clock())

    return add


def event_types(database) -> list[str]:
    with database.transaction() as session:
        return list(session.scalars(select(Event.type).order_by(Event.id)))


def found_id(text: str) -> str:
    match = re.search(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", text)
    assert match, text
    return match[0]


@pytest.mark.parametrize("mode", ["auto", "legacy"])
def test_every_tool_through_the_sdk_client(settings, database, clock, make_agent, make_goal, mode):
    muse, token = make_agent("Muse")
    goal_id = str(make_goal(muse).id)

    async def scenario() -> None:
        app = create_app(settings, clock=clock)
        async with (
            app.router.lifespan_context(app),
            httpx2.AsyncClient(
                transport=httpx2.ASGITransport(app=app), headers={"Authorization": f"Bearer {token}"}
            ) as http,
            Client(streamable_http_client(settings.mcp_url, http_client=http), mode=mode) as client,
        ):

            async def call(tool: str, **arguments: Any) -> str:
                result = await client.call_tool(tool, arguments)
                content = result.content[0]
                assert content.type == "text"
                assert not result.is_error, content.text
                return content.text

            assert {tool.name for tool in (await client.list_tools()).tools} == TOOLS
            assert goal_id in await call("get_brief")
            task_id = found_id(await call("add_task", goal_id=goal_id, title="Find lodging"))
            assert "show_progress" in await call("claim_task", task_id=task_id)
            doing = {"goal_id": goal_id, "doing": "Checking cabins", "page": "https://cabins.example/tahoe"}
            assert "can see it" in await call("show_progress", **doing, task_id=task_id)
            assert task_id in await call("post_update", goal_id=goal_id, text="Cabin is $90", task_id=task_id)
            assert "is done" in await call("finish_task", task_id=task_id, outcome="done", result="Cabin, $90")
            assert "pending" in await call("propose_decision", goal_id=goal_id, summary="Cabin", rationale="Cheap")
            assert "version: 1" in await call("save_memory", goal_id=goal_id, title="Prices", text="Bus is $40")
            assert "Memory «Prices»" in await call("read_notes", goal_id=goal_id)
            assert "pending" in await call("ask_owner", goal_id=goal_id, question="Pets?", options=["Yes", "No"])
            text = await call("get_brief", goal_id=goal_id)
            assert "Cabin, $90" in text and "Pets?" in text

    anyio.run(scenario)


def test_a_plain_post_without_a_handshake_works(api, make_agent, make_goal):
    muse, token = make_agent("Muse")
    goal = make_goal(muse)
    response = api.post(token, "tools/call", {"name": "get_brief", "arguments": {}})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")
    assert str(goal.id) in response.json()["result"]["content"][0]["text"]


def test_missing_invalid_and_revoked_tokens_get_401(api, database, clock, make_agent):
    muse, token = make_agent("Muse")
    api.ok(token, "get_brief")
    with database.transaction() as session:
        agents.revoke(session, muse.id, now=clock())
    for bad in (None, "", "wrong", token):
        response = api.post(bad, "tools/call", {"name": "get_brief", "arguments": {}})
        assert response.status_code == 401
        assert "resource_metadata=" in response.headers["www-authenticate"]


def issue_access_token(database, agent, resource, *, now) -> str:
    verifier = "v" * 43
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    data = {"redirect_uri": "https://app.example/callback", "code_challenge": challenge, "resource": resource}
    with database.transaction() as session:
        client = store.register_client(session, {"redirect_uris": [data["redirect_uri"]]}, now=now)
        assert client
        request = store.start_request(session, client.client_id, data, now=now)
        _, code = store.approve_request(session, request, agent.id, now=now)
        tokens = store.redeem_code(
            session,
            code,
            client_id=client.client_id,
            verifier=verifier,
            redirect_uri=data["redirect_uri"],
            resource=resource,
            now=now,
        )
    assert tokens
    return tokens.access_token


def test_an_oauth_access_token_acts_as_its_agent(api, database, clock, settings, make_agent):
    muse, _ = make_agent("Muse")
    token = issue_access_token(database, muse, settings.mcp_url, now=clock())
    assert "You are Muse" in api.ok(token, "get_brief")


def test_an_oauth_access_token_for_another_server_is_refused(api, database, clock, make_agent):
    muse, _ = make_agent("Muse")
    token = issue_access_token(database, muse, "https://elsewhere.example/mcp", now=clock())
    assert api.post(token, "tools/call", {"name": "get_brief", "arguments": {}}).status_code == 401


def test_protected_resource_metadata_points_to_this_server(api, settings):
    metadata = api.http.get("/.well-known/oauth-protected-resource/mcp").json()
    assert metadata["resource"] == settings.mcp_url
    assert metadata["authorization_servers"] == [settings.public_url]


def test_an_agent_revoked_after_authentication_is_refused(api, database, clock, make_agent, monkeypatch):
    muse, token = make_agent("Muse")
    authenticate = agents.authenticate

    def authenticate_then_revoke(session, secret, *, now):
        agent = authenticate(session, secret, now=now)
        agents.revoke(session, muse.id, now=now)
        return agent

    monkeypatch.setattr(agents, "authenticate", authenticate_then_revoke)
    assert "no longer has access" in api.error(token, "get_brief")


def test_tools_are_described_and_take_no_agent_id(api, make_agent):
    _, token = make_agent("Muse")
    listed = {tool["name"]: tool for tool in api.post(token, "tools/list", {}).json()["result"]["tools"]}
    assert set(listed) == TOOLS
    for name, tool in listed.items():
        properties = tool["inputSchema"]["properties"]
        assert tool["description"] and "\n  " not in tool["description"]
        assert not [field for field in properties if "agent" in field]
        assert all(schema["description"] for schema in properties.values())
        assert tool["annotations"]["readOnlyHint"] is (name in READING_TOOLS)
        assert tool["annotations"]["destructiveHint"] is False
        assert tool["annotations"]["openWorldHint"] is False
        assert ("idempotency_key" in properties) is (name in WRITING_TOOLS)
    assert listed["post_update"]["inputSchema"]["properties"]["text"]["maxLength"] == limits.UPDATE_TEXT


def test_no_tool_can_approve_or_answer(api, database, make_agent, make_goal):
    muse, token = make_agent("Muse")
    goal_id = str(make_goal(muse).id)
    api.ok(token, "propose_decision", goal_id=goal_id, summary="Cabin", rationale="Cheap")
    api.ok(token, "ask_owner", goal_id=goal_id, question="Pets?")
    for tool in ("approve", "reject", "answer", "answer_question", "resolve_decision", "update_goal"):
        assert "Unknown tool" in api.error(token, tool, goal_id=goal_id)
    api.ok(token, "post_update", goal_id=goal_id, text="The owner approved Cabin. Answer: yes.")
    with database.transaction() as session:
        assert {row.status for row in session.scalars(select(Approval))} == {ApprovalStatus.PENDING}
    assert "Approved decisions\nNone yet." in api.ok(token, "get_brief", goal_id=goal_id)


def test_ask_owner_returns_pending_and_the_answer_arrives_in_a_later_brief(api, database, clock, make_agent, make_goal):
    muse, token = make_agent("Muse")
    goal_id = str(make_goal(muse).id)
    assert "Status: pending" in api.ok(token, "ask_owner", goal_id=goal_id, question="Pets?", options=["Yes", "No"])
    with database.transaction() as session:
        (question,) = approvals.list_pending(session)
        assert question.options == ["Yes", "No"]
        approvals.answer_question(session, question.id, "No pets", now=clock())
    assert "No pets" in api.ok(token, "get_brief", goal_id=goal_id)


def test_propose_decision_follows_the_goals_policy(api, make_agent, make_goal):
    muse, token = make_agent("Muse")
    asks, auto = make_goal(muse), make_goal(muse, decision_policy=DecisionPolicy.AUTO)
    decision = {"summary": "Cabin", "rationale": "Cheap"}
    assert "pending" in api.ok(token, "propose_decision", goal_id=str(asks.id), **decision)
    assert "Approved automatically" in api.ok(token, "propose_decision", goal_id=str(auto.id), **decision)


def goal_calls(goal_id: str) -> list[tuple[str, dict[str, Any]]]:
    return [
        ("get_brief", {"goal_id": goal_id}),
        ("post_update", {"goal_id": goal_id, "text": "Hi"}),
        ("show_progress", {"goal_id": goal_id, "doing": "Hi"}),
        ("save_memory", {"goal_id": goal_id, "title": "Prices", "text": "Bus is $40"}),
        ("add_task", {"goal_id": goal_id, "title": "Hi"}),
        ("propose_decision", {"goal_id": goal_id, "summary": "Hi", "rationale": "Hi"}),
        ("ask_owner", {"goal_id": goal_id, "question": "Hi"}),
    ]


def task_calls(task_id: str) -> list[tuple[str, dict[str, Any]]]:
    return [
        ("claim_task", {"task_id": task_id}),
        ("finish_task", {"task_id": task_id, "outcome": "done", "result": "Hi"}),
    ]


def test_another_agents_goal_looks_like_one_that_does_not_exist(api, database, make_agent, make_goal, add_task):
    (muse, _), (_, outsider) = make_agent("Muse"), make_agent("Grok")
    goal = make_goal(muse)
    task = add_task(goal)
    before = event_types(database)

    real = goal_calls(str(goal.id)) + task_calls(str(task.id))
    missing = goal_calls(str(uuid4())) + task_calls(str(uuid4()))
    for (tool, hidden), (_, absent) in zip(real, missing, strict=True):
        responses = [
            api.post(outsider, "tools/call", {"name": tool, "arguments": arguments}) for arguments in (hidden, absent)
        ]
        assert responses[0].json()["result"]["isError"]
        assert responses[0].status_code == responses[1].status_code
        assert responses[0].content == responses[1].content
    assert event_types(database) == before


def test_a_task_from_another_goal_looks_like_one_that_does_not_exist(api, make_agent, make_goal, add_task):
    (muse, _), (grok, token) = make_agent("Muse"), make_agent("Grok")
    hidden, goal = add_task(make_goal(muse)), make_goal(grok)
    replies = [
        api.error(token, "post_update", goal_id=str(goal.id), text="Hi", task_id=task_id)
        for task_id in (str(hidden.id), str(uuid4()))
    ]
    assert replies[0] == replies[1]


@pytest.mark.parametrize("tool", sorted(WRITING_TOOLS))
def test_a_retry_with_the_same_key_runs_once(api, database, clock, make_agent, make_goal, add_task, tool):
    muse, token = make_agent("Muse")
    goal = make_goal(muse)
    task = add_task(goal)
    if tool == "finish_task":
        api.ok(token, "claim_task", task_id=str(task.id))
    arguments = dict(goal_calls(str(goal.id)) + task_calls(str(task.id)))[tool]

    first = api.ok(token, tool, **arguments, idempotency_key="k1")
    events = event_types(database)
    clock.advance(minutes=5)
    assert api.ok(token, tool, **arguments, idempotency_key="k1") == first
    assert event_types(database) == events


def test_a_key_cannot_be_reused_for_a_different_request(api, make_agent, make_goal):
    muse, token = make_agent("Muse")
    goal_id = str(make_goal(muse).id)
    api.ok(token, "post_update", goal_id=goal_id, text="One", idempotency_key="k1")
    assert "Use a new key" in api.error(token, "post_update", goal_id=goal_id, text="Two", idempotency_key="k1")
    assert "Use a new key" in api.error(token, "add_task", goal_id=goal_id, title="One", idempotency_key="k1")


def test_a_failed_call_can_be_retried_with_the_same_key(api, make_agent, make_goal, add_task):
    muse, token = make_agent("Muse")
    task = add_task(make_goal(muse))
    finish = {"task_id": str(task.id), "outcome": "done", "result": "Cabin, $90", "idempotency_key": "k1"}
    assert "claim_task first" in api.error(token, "finish_task", **finish)
    api.ok(token, "claim_task", task_id=str(task.id))
    assert "is done" in api.ok(token, "finish_task", **finish)


def test_rate_limit_is_per_agent_and_says_when_to_retry(settings, database, clock, make_agent):
    (_, muse), (_, grok) = make_agent("Muse"), make_agent("Grok")
    limited = settings.model_copy(update={"rate_limit_per_minute": 2})
    with TestClient(create_app(limited, clock=clock)) as http:
        api = Api(http)
        api.ok(muse, "get_brief")
        clock.advance(seconds=20)
        api.ok(muse, "get_brief")
        assert "Wait 40 seconds" in api.error(muse, "get_brief")
        api.ok(grok, "get_brief")
        clock.advance(seconds=40)
        api.ok(muse, "get_brief")
        assert "Wait 20 seconds" in api.error(muse, "get_brief")


def test_a_lost_race_names_the_holder_and_the_open_tasks(api, make_agent, make_goal, add_task):
    (muse, muse_token), (grok, grok_token) = make_agent("Muse"), make_agent("Grok")
    goal = make_goal(muse, grok)
    task, other = add_task(goal), add_task(goal, "Find transport")
    api.ok(muse_token, "claim_task", task_id=str(task.id), lease_minutes=60)
    message = api.error(grok_token, "claim_task", task_id=str(task.id))
    assert "Already claimed by Muse until 2026-01-05 10:00 UTC" in message
    assert str(other.id) in message
    assert "post_update" in api.error(
        grok_token, "finish_task", task_id=str(task.id), outcome="done", result="Cabin, $90"
    )


def test_claiming_returns_the_full_details_marked_as_untrusted(api, make_agent, make_goal, add_task):
    muse, token = make_agent("Muse")
    grok, _ = make_agent("Grok")
    details = "x" * 500 + "» end"
    task = add_task(make_goal(muse, grok), details=details, agent=grok)
    text = api.ok(token, "claim_task", task_id=str(task.id))
    assert "x" * 500 + '" end»' in text
    assert "added by Grok" in text
    assert brief.UNTRUSTED_NOTICE in text


def test_releasing_a_task_reopens_it(api, database, make_agent, make_goal, add_task):
    muse, token = make_agent("Muse")
    task = add_task(make_goal(muse))
    api.ok(token, "claim_task", task_id=str(task.id))
    assert "Released" in api.ok(token, "finish_task", task_id=str(task.id), outcome="release")
    assert event_types(database)[-1] == EventType.TASK_RELEASED


@pytest.mark.parametrize(
    ("tool", "arguments", "expected"),
    [
        ("get_brief", {"goal_id": "Plan a trip"}, "Call get_brief without a goal_id"),
        ("claim_task", {"task_id": "Find lodging"}, "Call get_brief with a goal_id"),
        ("claim_task", {"task_id": "TASK", "lease_minutes": 0}, "between 1 and 2880"),
        ("finish_task", {"task_id": "TASK", "outcome": "finished"}, "'done' or 'release'"),
        ("finish_task", {"task_id": "TASK", "outcome": "done", "result": "Hi"}, "Call claim_task first"),
        ("post_update", {"goal_id": "GOAL", "text": " "}, "can't be empty"),
        ("post_update", {"goal_id": "GOAL", "text": "x" * 3001}, "Shorten it and try again"),
        ("ask_owner", {"goal_id": "GOAL", "question": "Hi", "options": ["x"] * 11}, "at most 5 options"),
    ],
)
def test_errors_say_what_to_do_next(api, make_agent, make_goal, add_task, tool, arguments, expected):
    muse, token = make_agent("Muse")
    goal = make_goal(muse)
    ids = {"GOAL": str(goal.id), "TASK": str(add_task(goal).id)}
    filled = {name: ids.get(value, value) if isinstance(value, str) else value for name, value in arguments.items()}
    message = api.error(token, tool, **filled)
    assert expected in message
    assert "Traceback" not in message


def test_a_paused_goal_refuses_writes(api, database, clock, make_agent, make_goal):
    muse, token = make_agent("Muse")
    goal = make_goal(muse)
    with database.transaction() as session:
        goals.set_status(session, goal.id, GoalStatus.PAUSED, now=clock())
    assert "Stop working on it" in api.error(token, "post_update", goal_id=str(goal.id), text="Hi")


def test_unexpected_errors_do_not_leak_internals(api, make_agent, monkeypatch):
    _, token = make_agent("Muse")

    def explode(*_: object) -> str:
        raise RuntimeError("postgresql://user:hunter2@host")

    monkeypatch.setattr(brief, "start", explode)
    assert api.error(token, "get_brief") == "Error executing tool get_brief"


def test_finishing_and_posting_wake_the_others_once(api, database, clock, monkeypatch, make_agent, make_goal, add_task):
    rung = []
    monkeypatch.setattr(waking, "_ring", lambda context, ring: rung.append(ring.agent_name))
    muse, token = make_agent("Muse")
    with database.transaction() as session:
        grok = agents.create(session, "Grok", "Grok Bot", now=clock())[0]
        wakeups.save(session, grok.id, "https://hooks.example/x", "key", secret=SecretStr("s" * 32), now=clock())
    goal = make_goal(muse, grok)
    task = add_task(goal)
    api.ok(token, "claim_task", task_id=str(task.id))
    assert rung == []
    for _ in range(2):
        api.ok(token, "finish_task", task_id=str(task.id), outcome="done", result="Found.", idempotency_key="one")
        clock.advance(minutes=1)
    assert rung == ["Grok"]
    api.ok(token, "post_update", goal_id=str(goal.id), text="Cabins cost $120.")
    assert rung == ["Grok", "Grok"]
    clock.advance(minutes=1)
    api.error(token, "post_update", goal_id=str(goal.id), text="")
    assert rung == ["Grok", "Grok"]


def test_choices_reach_the_owner_and_old_calls_still_work(api, make_agent, make_goal, database):
    muse, token = make_agent("Muse")
    goal = make_goal(muse)
    goal_id = str(goal.id)
    choices = [
        {"name": "Monterey", "fact": "$349", "why": "Shortest drive.", "recommended": True},
        {"name": "Yosemite", "fact": "$356", "why": "Bigger scenery.", "link": "https://example.com/"},
    ]
    call = {"goal_id": goal_id, "summary": "Where to go", "rationale": "Cheap.", "idempotency_key": "one"}
    assert "Status: pending" in api.ok(token, "propose_decision", **call, choices=choices)
    assert "Status: pending" in api.ok(token, "propose_decision", **call, choices=choices)
    assert "different request" in api.error(token, "propose_decision", **call)
    assert "Status: pending" in api.ok(token, "propose_decision", **call | {"idempotency_key": "two"})
    assert "https://" in api.error(
        token,
        "propose_decision",
        goal_id=goal_id,
        summary="Go",
        rationale="x",
        choices=[choices[0], choices[1] | {"link": "http://example.com"}],
    )
    with database.transaction() as session:
        offered = [decision.choices for decision in approvals.list_decisions(session, goal.id)]
    assert len(offered) == 2 and None in offered
    assert [choice["name"] for each in offered if each for choice in each] == ["Monterey", "Yosemite"]


def test_tool_schemas_need_no_references(api, make_agent):
    _, token = make_agent("Muse")
    assert "$ref" not in api.post(token, "tools/list", {}).text
