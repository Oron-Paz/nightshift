import pytest

from nightshift import limits
from nightshift.errors import Conflict
from nightshift.models import DecisionPolicy, DecisionStatus, EventType, Task, TaskStatus
from nightshift.services import agents, approvals, events, tasks


def test_an_agent_can_hold_only_a_few_tasks_but_can_renew_them(database, clock, make_agent, make_goal):
    muse, _ = make_agent("Muse")
    goal = make_goal(muse)
    with database.transaction() as session:
        added = [tasks.add(session, goal.id, f"Task {n}", now=clock()) for n in range(limits.HELD_TASKS_PER_AGENT + 1)]
        for task in added[:-1]:
            tasks.claim(session, muse, task.id, now=clock())
        tasks.claim(session, muse, added[0].id, now=clock())
        with pytest.raises(Conflict, match="Finish or release one"):
            tasks.claim(session, muse, added[-1].id, now=clock())
        tasks.finish(session, muse, added[0].id, "release", now=clock())
        tasks.claim(session, muse, added[-1].id, now=clock())


def test_expired_claims_do_not_count_towards_the_limit(database, clock, make_agent, make_goal):
    muse, _ = make_agent("Muse")
    goal = make_goal(muse)
    with database.transaction() as session:
        for n in range(limits.HELD_TASKS_PER_AGENT):
            tasks.claim(session, muse, tasks.add(session, goal.id, f"Task {n}", now=clock()).id, now=clock())
        clock.advance(hours=7)
        tasks.claim(session, muse, tasks.add(session, goal.id, "Another", now=clock()).id, now=clock())


def test_agents_cannot_flood_a_goal_with_tasks_but_the_owner_can_add_more(database, clock, make_agent, make_goal):
    muse, _ = make_agent("Muse")
    goal = make_goal(muse)
    with database.transaction() as session:
        for n in range(limits.UNFINISHED_TASKS_PER_GOAL):
            tasks.add(session, goal.id, f"Task {n}", agent=muse, now=clock())
        with pytest.raises(Conflict, match="unfinished tasks"):
            tasks.add(session, goal.id, "One more", agent=muse, now=clock())
        tasks.add(session, goal.id, "From the owner", now=clock())


def test_automatic_approval_hands_over_to_the_owner_after_a_limit(database, clock, make_agent, make_goal):
    muse, _ = make_agent("Muse")
    goal = make_goal(muse, decision_policy=DecisionPolicy.AUTO)
    with database.transaction() as session:
        decisions = [
            approvals.propose_decision(session, muse, goal.id, f"Choice {n}", "Because.", now=clock())
            for n in range(limits.AUTO_APPROVED_DECISIONS_PER_GOAL + 1)
        ]
        assert {decision.status for decision in decisions[:-1]} == {DecisionStatus.APPROVED}
        assert decisions[-1].status == DecisionStatus.PROPOSED
        assert [request.decision_id for request in approvals.list_pending(session, goal.id)] == [decisions[-1].id]


def test_revoking_an_agent_frees_its_tasks_on_every_goal(database, clock, make_agent, make_goal):
    muse, _ = make_agent("Muse")
    goals = [make_goal(muse, title="First"), make_goal(muse, title="Second")]
    with database.transaction() as session:
        held = [tasks.add(session, goal.id, "Find lodging", now=clock()) for goal in goals]
        for task in held:
            tasks.claim(session, muse, task.id, now=clock())
    with database.transaction() as session:
        agents.revoke(session, muse.id, now=clock())
    with database.transaction() as session:
        for goal, task in zip(goals, held, strict=True):
            assert session.get_one(Task, task.id).status == TaskStatus.OPEN
            assert events.timeline(session, goal.id)[0].type == EventType.TASK_RELEASED
