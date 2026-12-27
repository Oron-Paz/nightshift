from concurrent.futures import ThreadPoolExecutor
from itertools import count
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from nightshift import limits
from nightshift.app import create_app
from nightshift.brief import TARGET_TOKENS
from nightshift.brief.text import estimate_tokens
from nightshift.models import DecisionPolicy
from nightshift.services import agents, approvals, goals, tasks, updates

from .attacker import ACCEPT, Caller

LIMIT = 5
HOSTILE_BRIEF_CHARS = 8000


def approve_all(database, clock, goal):
    with database.transaction() as session:
        for request in approvals.list_pending(session, goal.id):
            approvals.resolve_decision(session, request.id, approve=True, now=clock())


@pytest.fixture
def working_goal(database, clock, muse, goal):
    muse.do("propose_decision", goal_id=str(goal.id), summary="Stay at Pine Cabin", rationale="Cheap")
    approve_all(database, clock, goal)
    muse.do("propose_decision", goal_id=str(goal.id), summary="Rent a car", rationale="No bus")
    muse.do("claim_task", task_id=muse.add_task(goal.id, "Find a car"))
    muse.add_task(goal.id, "Find food")
    clock.advance(minutes=1)
    return goal


def assert_still_useful(brief: str) -> None:
    for line in ("Constraints: Under $400.", "«Stay at Pine Cabin»", "«Rent a car»", "«Find a car»", "«Find food»"):
        assert line in brief


def test_flooding_updates_and_tasks_hides_nothing_important(database, clock, mallory, muse, working_goal):
    with database.transaction() as session:
        for number in range(150):
            updates.post(session, mallory.agent, working_goal.id, f"{number} " + "spam " * 590, now=clock())
        for number in range(limits.UNFINISHED_TASKS_PER_GOAL - 2):
            title, details = f"{number} " + "spam " * 35, "spam " * 390
            tasks.add(session, working_goal.id, title, details, agent=mallory.agent, now=clock())
    brief = muse.brief(working_goal.id)
    assert_still_useful(brief)
    assert estimate_tokens(brief) <= TARGET_TOKENS


def test_flooding_the_owner_is_capped(mallory, goal):
    for _ in range(limits.PENDING_REQUESTS_PER_AGENT):
        mallory.do("ask_owner", goal_id=str(goal.id), question="Well?")
    assert mallory.call("ask_owner", goal_id=str(goal.id), question="Well?").refused
    assert mallory.call("propose_decision", goal_id=str(goal.id), summary="Well?", rationale="Now").refused


def ask_as_much_as_allowed(caller, goal_id, filler: str) -> None:
    options = [filler[: limits.OPTION].strip()] * limits.OPTIONS_COUNT
    for _ in range(limits.PENDING_REQUESTS_PER_AGENT):
        question = filler[: limits.QUESTION].strip()
        caller.do("ask_owner", goal_id=str(goal_id), question=question, options=options)


def test_flooding_requests_hides_nothing_important(mallory, muse, working_goal):
    ask_as_much_as_allowed(mallory, working_goal.id, "cheap cabin near the lake " * 20)
    brief = muse.brief(working_goal.id)
    assert_still_useful(brief)
    assert estimate_tokens(brief) <= TARGET_TOKENS


def test_one_agent_cannot_push_a_brief_past_a_fixed_size(make_goal, mallory, muse):
    goal = make_goal(mallory.agent, muse.agent, decision_policy=DecisionPolicy.AUTO)
    filler = "\U0001f3d5" * 1000
    for _ in range(limits.AUTO_APPROVED_DECISIONS_PER_GOAL):
        mallory.do("propose_decision", goal_id=str(goal.id), summary=filler[: limits.SUMMARY], rationale="Because")
    ask_as_much_as_allowed(mallory, goal.id, filler)
    assert mallory.call("propose_decision", goal_id=str(goal.id), summary="More", rationale="Because").refused
    assert len(muse.brief(goal.id)) <= HOSTILE_BRIEF_CHARS


def test_the_number_of_unfinished_tasks_is_capped(mallory, goal):
    for number in range(limits.UNFINISHED_TASKS_PER_GOAL):
        mallory.add_task(goal.id, f"spam {number}")
    assert "unfinished tasks" in mallory.call("add_task", goal_id=str(goal.id), title="one more").text


def test_one_agent_cannot_hold_more_tasks_than_the_limit(clock, mallory, muse, goal):
    wanted = [muse.add_task(goal.id, f"Task {number}") for number in range(limits.HELD_TASKS_PER_AGENT + 1)]
    for _ in range(6):
        for task in wanted:
            mallory.call("claim_task", task_id=task, lease_minutes=limits.MAX_LEASE_MINUTES)
        clock.advance(hours=47)
    assert "«Task" in muse.brief(goal.id).split("## Open tasks you could claim")[1].split("## ")[0]


@pytest.mark.parametrize("remedy", ["remove", "revoke", "cancel"])
def test_the_owner_can_free_tasks_held_by_a_bad_agent(database, clock, mallory, muse, goal, remedy):
    task = muse.add_task(goal.id, "Find lodging")
    for _ in range(5):
        mallory.do("claim_task", task_id=task, lease_minutes=limits.MAX_LEASE_MINUTES)
        clock.advance(hours=47)
    assert muse.call("claim_task", task_id=task).refused
    with database.transaction() as session:
        if remedy == "remove":
            goals.remove_agent(session, goal.id, mallory.id, now=clock())
        elif remedy == "cancel":
            tasks.cancel(session, UUID(task), now=clock())
            task = str(tasks.add(session, goal.id, "Find lodging", now=clock()).id)
        else:
            agents.revoke(session, mallory.id, now=clock())
    muse.do("claim_task", task_id=task)


@pytest.mark.parametrize("minutes", [0, -1, limits.MAX_LEASE_MINUTES + 1, 10**30])
def test_a_lease_cannot_be_longer_than_the_limit(mallory, goal, minutes):
    task = mallory.add_task(goal.id, "Find lodging")
    assert mallory.call("claim_task", task_id=task, lease_minutes=minutes).refused


@pytest.fixture
def limited(settings, database, clock, make_agent):
    app = create_app(settings.model_copy(update={"rate_limit_per_minute": LIMIT}), clock=clock)
    with TestClient(app, raise_server_exceptions=False) as client:
        yield Caller(client, *make_agent("Hasty"))


def test_the_rate_limit_cannot_be_dodged_with_headers(limited):
    replies = [
        limited.call(
            "get_brief", headers={"X-Forwarded-For": f"10.0.0.{n}", "Mcp-Session-Id": f"s{n}", "User-Agent": f"{n}"}
        )
        for n in range(LIMIT + 3)
    ]
    assert [reply.refused for reply in replies] == [False] * LIMIT + [True] * 3
    assert "Wait 60 seconds" in replies[-1].text


def test_the_rate_limit_holds_for_simultaneous_calls(limited):
    with ThreadPoolExecutor(8) as pool:
        replies = list(pool.map(lambda _: limited.call("get_brief"), range(LIMIT * 4)))
    assert sum(not reply.refused for reply in replies) == LIMIT


def test_a_new_token_does_not_reset_the_rate_limit(database, limited):
    for _ in range(LIMIT):
        limited.do("get_brief")
    with database.transaction() as session:
        agent, token = agents.rotate_token(session, limited.id)
    assert Caller(limited.web, agent, token).call("get_brief").refused


def test_failed_calls_count_towards_the_rate_limit(limited):
    for _ in range(LIMIT):
        assert limited.call("get_brief", goal_id="nonsense").refused
    assert "Too many calls" in limited.call("get_brief").text


def test_malformed_calls_count_towards_the_rate_limit(limited):
    for _ in range(LIMIT):
        assert limited.call("add_task", title={"not": "text"}).refused
    assert "Too many calls" in limited.call("get_brief").text


def test_batching_does_not_dodge_the_rate_limit(limited):
    ids = count(1)
    call = {"jsonrpc": "2.0", "method": "tools/call", "params": {"name": "get_brief", "arguments": {}}}
    batch = [{**call, "id": next(ids)} for _ in range(LIMIT * 4)]
    response = limited.web.post("/mcp", json=batch, headers={**ACCEPT, "Authorization": f"Bearer {limited.token}"})
    assert response.status_code == 400 or response.text.count("You are Hasty") <= LIMIT


def test_one_agent_reaching_its_limit_does_not_affect_another(limited, make_agent):
    for _ in range(LIMIT * 2):
        limited.call("get_brief")
    Caller(limited.web, *make_agent("Calm")).do("get_brief")
