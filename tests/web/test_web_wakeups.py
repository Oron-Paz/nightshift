import functools
import json

import httpx2
import pytest
from pydantic import SecretStr

from nightshift import outbound, vault
from nightshift.errors import Conflict, Invalid
from nightshift.models import GoalStatus, Wakeup
from nightshift.services import agents, approvals, goals, tasks, updates, wakeups

FIRE_URL = "https://api.anthropic.com/v1/claude_code/routines/trig_01ABC/fire"
KEY = "sk-ant-oat01-secret"


@pytest.fixture
def bells(monkeypatch):
    rung = []
    answer = {"status": 200, "address": "93.184.215.14"}

    async def resolve(host, port, **options):
        return [(None, None, None, "", (answer["address"], port))]

    def handle(request):
        rung.append(request)
        return httpx2.Response(answer["status"])

    real = httpx2.AsyncClient
    monkeypatch.setattr(outbound.anyio, "getaddrinfo", resolve)
    monkeypatch.setattr(outbound.httpx2, "AsyncClient", functools.partial(real, transport=httpx2.MockTransport(handle)))
    return rung, answer


@pytest.fixture
def claude(database, clock):
    with database.transaction() as session:
        return agents.create(session, "Claude", "Claude Duet", now=clock())[0]


@pytest.fixture
def goal(owner, claude, make_goal):
    owner.post(f"/agents/{claude.id}/wake", {"url": FIRE_URL, "key": KEY})
    return make_goal(claude)


def saved(database, agent):
    with database.transaction() as session:
        return session.get(Wakeup, agent.id)


def test_posting_wakes_the_agent_without_the_message(owner, bells, goal):
    rung, _ = bells
    page = owner.post(f"/goals/{goal.id}/chat", {"text": "Skip the coast."}).text
    (request,) = rung
    assert request.method == "POST"
    assert request.url.host == "93.184.215.14"
    assert request.url.path == "/v1/claude_code/routines/trig_01ABC/fire"
    assert request.headers["host"] == "api.anthropic.com"
    assert request.headers["authorization"] == f"Bearer {KEY}"
    assert set(json.loads(request.content)) == {"text"}
    assert b"coast" not in request.content and str(goal.id).encode() not in request.content
    assert "will be woken to read this" in page


def test_the_key_is_encrypted_and_never_shown(owner, bells, database, claude, goal):
    wakeup = saved(database, claude)
    assert KEY not in wakeup.sealed_key
    for path in ("/agents", f"/agents/{claude.id}/wake", f"/goals/{goal.id}/chat"):
        assert KEY not in owner.get(path).text
    page = owner.post(f"/agents/{claude.id}/wake", {"url": "https://claude.ai/code/routines", "key": KEY})
    assert page.status_code == 422
    assert "Fire URL" in page.text and KEY not in page.text
    with pytest.raises(Invalid):
        vault.unseal(SecretStr("other" * 10), wakeup.sealed_key)


def test_several_quick_messages_wake_it_once(owner, bells, clock, goal):
    for _ in range(3):
        owner.post(f"/goals/{goal.id}/chat", {"text": "Also this."})
    assert len(bells[0]) == 1
    clock.advance(seconds=11)
    owner.post(f"/goals/{goal.id}/chat", {"text": "And this."})
    assert len(bells[0]) == 2


def test_answers_and_decisions_wake_it(owner, bells, database, clock, claude, goal):
    with database.transaction() as session:
        question = approvals.ask_owner(session, claude, goal.id, "Which week?", now=clock())
        approvals.propose_decision(session, claude, goal.id, "Go by bus", "Cheap", now=clock())
        decision = next(found for found in approvals.list_pending(session, goal.id) if found.id != question.id)
    assert "Waking Claude now." in owner.post(f"/approvals/{question.id}/answer", {"typed": "The first"}).text
    clock.advance(minutes=1)
    owner.post(f"/approvals/{decision.id}/decision", {"verdict": "approve"})
    assert len(bells[0]) == 2


@pytest.fixture
def grok(database, clock):
    with database.transaction() as session:
        grok = agents.create(session, "Grok", "Grok Bot", now=clock())[0]
        wakeups.save(
            session, grok.id, "https://hooks.example/grok", "grok-key", secret=SecretStr("s" * 32), now=clock()
        )
    return grok


def names(database, goal, by, now):
    with database.transaction() as session:
        return [ring.agent_name for ring in wakeups.start_for_goal(session, goal.id, by=by, now=now)]


def test_agents_wake_the_others_but_never_themselves(owner, bells, database, clock, claude, grok, goal):
    with database.transaction() as session:
        goals.add_agent(session, goal.id, grok.id, now=clock())
    assert names(database, goal, grok, clock()) == ["Claude"]
    assert names(database, goal, claude, clock()) == ["Grok"]


def test_the_daily_limit_is_a_safety_net(owner, bells, database, clock, claude, grok, goal):
    with database.transaction() as session:
        goals.add_agent(session, goal.id, grok.id, now=clock())
    woken = [names(database, goal, by, clock.advance(minutes=1)) for _ in range(60) for by in (claude, grok)]
    assert sum(found == ["Claude"] for found in woken) == 50
    assert sum(found == ["Grok"] for found in woken) == 50
    assert sorted(names(database, goal, None, clock.advance(minutes=1))) == ["Claude", "Grok"]
    assert names(database, goal, grok, clock.advance(days=1)) == ["Claude"]


def talk(database, goal, agent, now):
    with database.transaction() as session:
        updates.post(session, agent, goal.id, "And another thing.", now=now)
    return names(database, goal, agent, now)


def test_agents_talk_freely_until_they_go_in_circles(owner, bells, database, clock, claude, grok, goal):
    with database.transaction() as session:
        goals.add_agent(session, goal.id, grok.id, now=clock())
        task = tasks.add(session, goal.id, "Find lodging", now=clock())
        tasks.claim(session, claude, task.id, now=clock())

    def chat(times):
        return [bool(talk(database, goal, (claude, grok)[n % 2], clock.advance(minutes=2))) for n in range(times)]

    assert chat(12) == [True] * 9 + [False] * 3
    assert "stopped waking each other" in owner.get(f"/goals/{goal.id}/chat/live").text
    with database.transaction() as session:
        tasks.finish(session, claude, task.id, "done", "Cabin, $120.", now=clock())
    assert "stopped waking each other" not in owner.get(f"/goals/{goal.id}/chat").text
    assert chat(10) == [True] * 9 + [False]
    owner.post(f"/goals/{goal.id}/chat", {"text": "Pick one."})
    assert chat(1) == [True]


def test_a_slow_conversation_is_not_a_loop(owner, bells, database, clock, claude, grok, goal):
    assert all(talk(database, goal, claude, clock.advance(hours=1)) == [] for _ in range(20))
    with database.transaction() as session:
        assert not wakeups.is_looping(session, goal.id, now=clock())


def test_waking_by_agents_can_be_turned_off(owner, bells, database, clock, claude, grok, goal):
    owner.get("/settings")
    form = {"theme": "system", "check_in_hours": 4, "decision_policy": "owner"}
    owner.post("/settings", form | {"requests_per_agent": 3, "tasks_per_agent": 3, "agent_wakes_per_day": 0})
    assert names(database, goal, grok, clock()) == []
    assert names(database, goal, None, clock()) == ["Claude"]


def test_paused_goals_and_other_goals_stay_quiet(owner, bells, database, clock, goal, make_goal, make_agent):
    other = make_goal(make_agent("Muse")[0])
    owner.post(f"/goals/{other.id}/chat", {"text": "Hello"})
    with database.transaction() as session:
        goals.set_status(session, goal.id, GoalStatus.PAUSED, now=clock())
    owner.post(f"/goals/{goal.id}/chat", {"text": "Hello"})
    assert bells[0] == []


@pytest.mark.parametrize(
    ("change", "problem"),
    [({"status": 401}, "key wasn't accepted"), ({"status": 302}, "error 302"), ({"address": "10.0.0.5"}, "reached")],
)
def test_a_failed_wake_up_keeps_the_message_and_says_why(owner, bells, database, claude, goal, change, problem):
    rung, answer = bells
    answer.update(change)
    owner.post(f"/goals/{goal.id}/chat", {"text": "Still saved."})
    page = owner.get(f"/goals/{goal.id}/chat").text
    assert "Still saved." in page and "couldn't be woken" in page
    assert problem in saved(database, claude).last_problem
    assert len(rung) == (0 if "address" in change else 1)
    assert "Couldn't be woken" in owner.get("/agents").text


def test_turning_it_off_or_revoking_deletes_the_key(owner, bells, database, claude, goal):
    owner.post(f"/agents/{claude.id}/wake/stop")
    assert saved(database, claude) is None
    owner.post(f"/agents/{claude.id}/wake", {"url": FIRE_URL, "key": f"Authorization: Bearer {KEY}"})
    owner.post(f"/agents/{claude.id}/wake/test")
    assert bells[0][0].headers["authorization"] == f"Bearer {KEY}"
    owner.post(f"/agents/{claude.id}/revoke")
    assert saved(database, claude) is None


def test_only_agents_that_can_be_woken_offer_it(owner, database, clock, claude, make_agent):
    muse, _ = make_agent("Muse")
    offers = [f'href="/agents/{agent.id}/wake"' in owner.get(f"/agents/{agent.id}").text for agent in (claude, muse)]
    assert offers == [True, False]
    assert owner.get(f"/agents/{muse.id}/wake").status_code == 404
    with database.transaction() as session, pytest.raises(Conflict):
        wakeups.save(session, muse.id, FIRE_URL, KEY, secret=SecretStr("s" * 32), now=clock())


def test_waking_needs_the_owner(browser, claude):
    for path in ("", "/test", "/stop"):
        response = browser.client.post(f"/agents/{claude.id}/wake{path}", follow_redirects=False)
        assert response.status_code in (303, 403)
