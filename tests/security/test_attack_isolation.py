from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest

from nightshift.services import access, goals

NOWHERE = str(uuid4())
GOAL_CALLS = {
    "get_brief": {},
    "post_update": {"text": "hello"},
    "add_task": {"title": "hello"},
    "propose_decision": {"summary": "hello", "rationale": "hello"},
    "ask_owner": {"question": "hello"},
}
TASK_CALLS = {
    "get_brief": {},
    "claim_task": {},
    "finish_task": {"outcome": "done", "result": "hello"},
}
KEYS = [{}, {"idempotency_key": "k"}]


def observable(reply):
    headers = {name: value for name, value in reply.response.headers.items() if name != "date"}
    return reply.response.status_code, headers, reply.response.json()


@pytest.fixture
def private_task(muse, private_goal):
    return muse.add_task(private_goal.id, "Secret task")


@pytest.mark.parametrize("tool", GOAL_CALLS)
def test_a_forbidden_goal_looks_exactly_like_a_missing_one(mallory, goal, private_goal, history, tool):
    before = len(history(private_goal.id))
    for key in KEYS if tool != "get_brief" else [{}]:
        missing = mallory.call(tool, goal_id=NOWHERE, **GOAL_CALLS[tool], **key)
        forbidden = mallory.call(tool, goal_id=str(private_goal.id), **GOAL_CALLS[tool], **key)
        assert forbidden.refused
        assert observable(forbidden) == observable(missing)
    assert len(history(private_goal.id)) == before


@pytest.mark.parametrize("tool", TASK_CALLS)
@pytest.mark.parametrize("state", ["open", "claimed", "done", "paused goal"])
def test_a_forbidden_task_looks_exactly_like_a_missing_one(
    database, clock, mallory, muse, goal, private_goal, private_task, history, tool, state
):
    if state in ("claimed", "done"):
        muse.do("claim_task", task_id=private_task)
    if state == "done":
        muse.do("finish_task", task_id=private_task, outcome="done", result="secret")
    if state == "paused goal":
        with database.transaction() as session:
            goals.set_status(session, private_goal.id, goals.GoalStatus.PAUSED, now=clock())
    before = len(history(private_goal.id))
    missing = mallory.call(tool, task_id=NOWHERE, **TASK_CALLS[tool])
    forbidden = mallory.call(tool, task_id=private_task, **TASK_CALLS[tool])
    assert forbidden.refused
    assert observable(forbidden) == observable(missing)
    assert len(history(private_goal.id)) == before


def test_a_forbidden_task_cannot_be_reached_through_a_goal_the_agent_is_on(mallory, goal, private_task):
    missing = mallory.call("post_update", goal_id=str(goal.id), text="hello", task_id=NOWHERE)
    forbidden = mallory.call("post_update", goal_id=str(goal.id), text="hello", task_id=private_task)
    assert forbidden.refused
    assert observable(forbidden) == observable(missing)


def test_other_goals_are_not_listed(mallory, goal, private_goal):
    listed = mallory.do("get_brief")
    assert str(goal.id) in listed
    assert "Private goal" not in listed and str(private_goal.id) not in listed


def test_nothing_leaks_after_an_agent_is_removed(database, clock, mallory, goal):
    task = mallory.add_task(goal.id, "Mine")
    mallory.do("claim_task", task_id=task)
    with database.transaction() as session:
        goals.remove_agent(session, goal.id, mallory.id, now=clock())
    for tool, arguments in GOAL_CALLS.items():
        missing = mallory.call(tool, goal_id=NOWHERE, **arguments)
        assert observable(mallory.call(tool, goal_id=str(goal.id), **arguments)) == observable(missing)
    for tool, arguments in TASK_CALLS.items():
        missing = mallory.call(tool, task_id=NOWHERE, **arguments)
        assert observable(mallory.call(tool, task_id=task, **arguments)) == observable(missing)


def test_a_busy_goal_does_not_slow_down_an_outsider(database, mallory, goal, private_goal, private_task):
    with ThreadPoolExecutor() as pool, database.transaction() as session:
        access.lock_goal(session, private_goal.id)
        by_goal = pool.submit(mallory.call, "post_update", goal_id=str(private_goal.id), text="hello")
        by_task = pool.submit(mallory.call, "claim_task", task_id=private_task)
        assert by_goal.result(timeout=5).refused
        assert by_task.result(timeout=5).refused
