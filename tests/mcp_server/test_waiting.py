from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from nightshift.app import create_app
from nightshift.mcp_server import waiting
from nightshift.models import GoalStatus, Wait
from nightshift.services import goals, preferences, tasks, updates, waits, wakeups

CAPABILITIES = {"extensions": {waiting.TASKS: {}}}


class App:
    """Speaks to the server the way Claude does: each request says that background tasks are supported."""

    def __init__(self, http: TestClient, token: str) -> None:
        self.http, self.token = http, token

    def send(self, method, params, *, name, capabilities=CAPABILITIES):
        meta = {
            "io.modelcontextprotocol/protocolVersion": "2026-07-28",
            "io.modelcontextprotocol/clientInfo": {"name": "claude", "version": "1"},
            "io.modelcontextprotocol/clientCapabilities": capabilities,
        }
        headers = {
            "Accept": "application/json, text/event-stream",
            "Authorization": f"Bearer {self.token}",
            "MCP-Protocol-Version": "2026-07-28",
            "Mcp-Method": method,
            "Mcp-Name": name,
        }
        body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": {**params, "_meta": meta}}
        return self.http.post("/mcp", headers=headers, json=body).json()

    def call(self, tool, **options):
        return self.send("tools/call", {"name": tool, "arguments": {}}, name=tool, **options)["result"]

    def wait(self):
        return self.call("wait_for_news")

    def check(self, task, method="tasks/get", **options):
        return self.send(method, {"taskId": task}, name=task, **options)


@pytest.fixture
def http(settings, database, clock):
    with TestClient(create_app(settings, clock=clock)) as http:
        yield http


@pytest.fixture
def team(make_agent, make_goal):
    (claude, claude_token), (grok, grok_token) = make_agent("Claude"), make_agent("Grok")
    return claude, claude_token, grok, grok_token, make_goal(claude, grok)


@pytest.fixture
def claude(http, team):
    app = App(http, team[1])
    app.call("get_brief")
    return app


def say(database, clock, goal, text="Skip the coast.", agent=None):
    with database.transaction() as session:
        if agent:
            updates.post(session, agent, goal.id, text, now=clock())
        else:
            updates.post_as_owner(session, goal.id, text, now=clock())


def status(claude, task):
    return claude.check(task)["result"]["status"]


def test_a_message_from_the_owner_ends_the_wait(claude, database, clock, team):
    goal = team[4]
    task = claude.wait()
    assert task["resultType"] == "task" and task["status"] == "working"
    assert {"taskId", "createdAt", "lastUpdatedAt", "ttlMs", "pollIntervalMs"} <= set(task)
    assert status(claude, task["taskId"]) == "working"
    say(database, clock, goal)
    done = claude.check(task["taskId"])["result"]
    assert (done["resultType"], done["status"]) == ("complete", "completed")
    text = done["result"]["content"][0]["text"]
    assert str(goal.id) in text and "coast" not in text
    assert "Skip the coast." in claude.call("get_brief")["content"][0]["text"]
    assert claude.check(task["taskId"])["result"]["result"] == done["result"]
    assert claude.wait()["status"] == "working"


def test_unread_news_is_answered_at_once(claude, database, clock, team):
    say(database, clock, team[4])
    answer = claude.wait()
    assert answer["resultType"] == "complete"
    assert "Something is new" in answer["content"][0]["text"]


def test_a_new_goal_ends_the_wait(claude, clock, team, make_goal):
    task = claude.wait()["taskId"]
    goal = make_goal(team[0], title="Find a dentist")
    assert str(goal.id) in claude.check(task)["result"]["result"]["content"][0]["text"]


def test_other_agents_end_the_wait_but_its_own_work_does_not(claude, database, clock, team):
    me, _, grok, _, goal = team
    task = claude.wait()["taskId"]
    say(database, clock, goal, agent=me)
    assert status(claude, task) == "working"
    with database.transaction() as session:
        tasks.add(session, goal.id, "Find lodging", agent=grok, now=clock())
    assert status(claude, task) == "working"
    say(database, clock, goal, agent=grok)
    assert status(claude, task) == "completed"


def test_loops_and_the_daily_limit_hold_back_agents_but_not_the_owner(claude, database, clock, team):
    _, _, grok, _, goal = team
    task = claude.wait()["taskId"]
    with database.transaction() as session:
        for _ in range(10):
            updates.post(session, grok, goal.id, "And another thing.", now=clock())
    assert status(claude, task) == "working"
    clock.advance(days=1)
    with database.transaction() as session:
        preferences.get(session)
        session.merge(preferences.get(session)).agent_wakes_per_day = 0
    say(database, clock, goal, agent=grok)
    assert status(claude, task) == "working"
    say(database, clock, goal)
    assert status(claude, task) == "completed"


def test_paused_goals_stay_quiet(claude, database, clock, team):
    task = claude.wait()["taskId"]
    say(database, clock, team[4])
    with database.transaction() as session:
        goals.set_status(session, team[4].id, GoalStatus.PAUSED, now=clock())
    assert status(claude, task) == "working"


def test_only_one_chat_listens_at_a_time(claude, database, clock):
    first = claude.wait()["taskId"]
    assert "already waiting" in claude.wait()["content"][0]["text"]
    clock.advance(minutes=3)
    second = claude.wait()["taskId"]
    assert status(claude, first) == "cancelled"
    assert status(claude, second) == "working"


def test_a_listening_agent_is_not_also_woken_from_outside(claude, database, clock, settings, team):
    me, *_, goal = team
    with database.transaction() as session:
        me = session.merge(me)
        me.kind = "Grok Bot"
        wakeups.save(session, me.id, "https://hooks.example/x", "key", secret=settings.secret_key, now=clock())
    task = claude.wait()["taskId"]
    with database.transaction() as session:
        assert wakeups.start_for_goal(session, goal.id, now=clock()) == []
    claude.check(task, "tasks/cancel")
    with database.transaction() as session:
        assert len(wakeups.start_for_goal(session, goal.id, now=clock())) == 1


def test_a_wait_belongs_to_one_agent(claude, http, team):
    task = claude.wait()["taskId"]
    grok = App(http, team[3])
    for method in ("tasks/get", "tasks/cancel"):
        for wrong in (task, str(uuid4()), "nonsense"):
            assert grok.check(wrong, method)["error"]["code"] == -32602
    assert claude.check(task, capabilities={})["error"]["code"] == -32021
    assert status(claude, task) == "working"


def test_a_long_wait_ends_before_apps_forget_it(claude, clock):
    task = claude.wait()["taskId"]
    clock.advance(days=6)
    assert "call wait_for_news again" in claude.check(task)["result"]["result"]["content"][0]["text"]


def test_apps_without_background_tasks_get_an_answer_soon(claude, database, clock, monkeypatch, team):
    monkeypatch.setattr(waiting, "HOLD_SECONDS", 0.3)
    monkeypatch.setattr(waiting, "HOLD_CHECK_SECONDS", 0.05)
    assert "Nothing new yet" in claude.call("wait_for_news", capabilities={})["content"][0]["text"]
    say(database, clock, team[4])
    assert "Something is new" in claude.call("wait_for_news", capabilities={})["content"][0]["text"]


def test_an_app_that_gave_up_on_its_call_can_wait_again(claude, database, clock, monkeypatch, team):
    with database.transaction() as session:
        abandoned = waits.start(session, session.merge(team[0]), held=True, now=clock()).id
    monkeypatch.setattr(waiting, "HOLD_SECONDS", 0.1)
    monkeypatch.setattr(waiting, "HOLD_CHECK_SECONDS", 0.05)
    assert "Nothing new yet" in claude.call("wait_for_news", capabilities={})["content"][0]["text"]
    with database.transaction() as session:
        assert session.get_one(Wait, abandoned).status == "cancelled"
    task = claude.wait()["taskId"]
    assert "already waiting" in claude.call("wait_for_news", capabilities={})["content"][0]["text"]
    assert status(claude, task) == "working"
