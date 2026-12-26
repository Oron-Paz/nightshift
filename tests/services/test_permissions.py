from uuid import uuid4

import pytest

from nightshift import brief
from nightshift.errors import Conflict, NotFound
from nightshift.models import GoalAgent, GoalStatus
from nightshift.services import agents, approvals, goals, tasks, updates

GOAL_ACTIONS = {
    "brief": lambda s, agent, goal_id, now: brief.build(s, agent, goal_id, now=now),
    "post": lambda s, agent, goal_id, now: updates.post(s, agent, goal_id, "Hi", now=now),
    "add": lambda s, agent, goal_id, now: tasks.add(s, goal_id, "Find food", agent=agent, now=now),
    "propose": lambda s, agent, goal_id, now: approvals.propose_decision(s, agent, goal_id, "Train", "Cheap", now=now),
    "ask": lambda s, agent, goal_id, now: approvals.ask_owner(s, agent, goal_id, "Which day?", now=now),
}
TASK_ACTIONS = {
    "claim": lambda s, agent, task_id, now: tasks.claim(s, agent, task_id, now=now),
    "finish": lambda s, agent, task_id, now: tasks.finish(s, agent, task_id, "done", "Hostel", now=now),
}
goal_actions = pytest.mark.parametrize("action", GOAL_ACTIONS.values(), ids=GOAL_ACTIONS)
goal_writes = pytest.mark.parametrize("action", list(GOAL_ACTIONS.values())[1:], ids=list(GOAL_ACTIONS)[1:])
task_actions = pytest.mark.parametrize("action", TASK_ACTIONS.values(), ids=TASK_ACTIONS)


@pytest.fixture
def muse(make_agent):
    return make_agent("Muse")[0]


@pytest.fixture
def goal(muse, make_goal):
    return make_goal(muse)


@pytest.fixture
def task(database, clock, goal):
    with database.transaction() as session:
        return tasks.add(session, goal.id, "Find lodging", now=clock())


@pytest.fixture
def refusal(database, clock):
    def run(error, action, agent, target):
        with pytest.raises(error) as caught, database.transaction() as session:
            action(session, agent, target, clock())
        return str(caught.value)

    return run


@goal_actions
def test_outsider_cannot_tell_a_goal_exists(make_agent, goal, refusal, action):
    outsider, _ = make_agent("Grok")
    assert refusal(NotFound, action, outsider, goal.id) == refusal(NotFound, action, outsider, uuid4())


@task_actions
def test_outsider_cannot_tell_a_task_exists(make_agent, task, refusal, action):
    outsider, _ = make_agent("Grok")
    assert refusal(NotFound, action, outsider, task.id) == refusal(NotFound, action, outsider, uuid4())


def test_update_cannot_mention_a_task_from_another_goal(database, clock, muse, make_goal, task):
    other = make_goal(muse, title="Another goal")
    messages = set()
    for task_id in (task.id, uuid4()):
        with pytest.raises(NotFound) as caught, database.transaction() as session:
            updates.post(session, muse, other.id, "Hi", task_id, now=clock())
        messages.add(str(caught.value))
    assert len(messages) == 1


@pytest.mark.parametrize("status", [GoalStatus.PAUSED, GoalStatus.DONE, GoalStatus.CANCELLED])
def test_inactive_goal_refuses_agent_writes(database, clock, muse, goal, task, refusal, status):
    with database.transaction() as session:
        goals.set_status(session, goal.id, status, now=clock())
    writes = [(action, goal.id) for name, action in GOAL_ACTIONS.items() if name != "brief"]
    writes += [(action, task.id) for action in TASK_ACTIONS.values()]
    for action, target in writes:
        assert f"This goal is {status}" in refusal(Conflict, action, muse, target)


@goal_actions
def test_agent_revoked_after_authenticating_is_refused(database, clock, muse, goal, refusal, action):
    with database.transaction() as session:
        agents.revoke(session, muse.id, now=clock())
    refusal(NotFound, action, muse, goal.id)


def test_revoked_agent(database, clock, make_agent, goal):
    grok, token = make_agent("Grok")
    with database.transaction() as session:
        assert agents.authenticate(session, token, now=clock())
        first = agents.revoke(session, grok.id, now=clock()).revoked_at
        assert agents.revoke(session, grok.id, now=clock.advance(hours=1)).revoked_at == first
        assert agents.authenticate(session, token, now=clock()) is None
        with pytest.raises(Conflict):
            agents.rotate_token(session, grok.id)
        with pytest.raises(Conflict):
            goals.add_agent(session, goal.id, grok.id, now=clock())


def test_rotating_a_token_replaces_it(database, clock, make_agent):
    muse, old = make_agent("Muse")
    with database.transaction() as session:
        _, new = agents.rotate_token(session, muse.id)
    with database.transaction() as session:
        assert agents.authenticate(session, old, now=clock()) is None
        current = agents.authenticate(session, new, now=clock())
        assert current and current.id == muse.id


@goal_writes
def test_write_confirms_only_the_events_already_offered(database, clock, muse, goal, last_event, action):
    offered = last_event()
    with database.transaction() as session:
        brief.build(session, muse, goal.id, now=clock())
        action(session, muse, goal.id, clock())
        action(session, muse, goal.id, clock())
    with database.transaction() as session:
        assert session.get_one(GoalAgent, (goal.id, muse.id)).last_event_seen == offered
