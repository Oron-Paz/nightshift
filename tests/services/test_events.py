from functools import partial
from typing import Any

import pytest
from sqlalchemy import delete, select, text, update
from sqlalchemy.exc import DBAPIError

from nightshift.errors import NightshiftError
from nightshift.models import DecisionPolicy, Event, EventType, Goal, GoalStatus, Task
from nightshift.services import approvals, goals, tasks, updates

GOAL_FIELDS: dict[str, Any] = {
    "title": "Plan a trip",
    "definition_of_done": "A day-by-day plan with prices.",
    "constraints": "Under $400.",
    "deadline": None,
    "decision_policy": DecisionPolicy.OWNER,
}
NO_TITLE: dict[str, Any] = GOAL_FIELDS | {"title": ""}


@pytest.fixture
def scene(database, clock, make_agent, make_goal):
    muse, _ = make_agent("Muse")
    goal = make_goal(muse)
    with database.transaction() as session:
        task = tasks.add(session, goal.id, "Find lodging", now=clock())
    return muse, goal, task


@pytest.fixture
def records(database, last_event, event_types):
    """Run an action and return the events it wrote."""

    def run(action):
        before = last_event()
        with database.transaction() as session:
            action(session)
        return event_types(before)

    return run


def test_each_task_change_writes_one_event(clock, scene, records):
    muse, goal, task = scene
    claim = partial(tasks.claim, agent=muse, task_id=task.id, now=clock())
    assert records(lambda s: tasks.add(s, goal.id, "Find food", agent=muse, now=clock())) == [EventType.TASK_ADDED]
    assert records(claim) == [EventType.TASK_CLAIMED]
    assert records(claim) == [EventType.TASK_CLAIM_RENEWED]
    assert records(lambda s: tasks.finish(s, muse, task.id, "release", now=clock())) == [EventType.TASK_RELEASED]
    assert records(claim) == [EventType.TASK_CLAIMED]
    assert records(lambda s: tasks.finish(s, muse, task.id, "done", "Hostel", now=clock())) == [EventType.TASK_DONE]
    assert records(lambda s: updates.post(s, muse, goal.id, "Hi", now=clock())) == [EventType.UPDATE_POSTED]


def test_each_owner_change_writes_one_event(clock, scene, records):
    muse, goal, task = scene
    changed = GOAL_FIELDS | {"title": "Plan a longer trip"}
    pause = partial(goals.set_status, goal_id=goal.id, status=GoalStatus.PAUSED, now=clock())
    rename = partial(goals.update, goal_id=goal.id, **changed, now=clock())
    remove = partial(goals.remove_agent, goal_id=goal.id, agent_id=muse.id, now=clock())
    add = partial(goals.add_agent, goal_id=goal.id, agent_id=muse.id, now=clock())
    assert records(rename) == [EventType.GOAL_UPDATED]
    assert records(rename) == []
    assert records(pause) == [EventType.GOAL_STATUS_CHANGED]
    assert records(pause) == []
    assert records(remove) == [EventType.AGENT_REMOVED]
    assert records(add) == [EventType.AGENT_ADDED]
    assert records(add) == []
    assert records(lambda s: tasks.cancel(s, task.id, now=clock())) == [EventType.TASK_CANCELLED]


def test_removing_an_agent_releases_its_tasks(database, clock, scene, records):
    muse, goal, task = scene
    with database.transaction() as session:
        tasks.claim(session, muse, task.id, now=clock())
    remove = partial(goals.remove_agent, goal_id=goal.id, agent_id=muse.id, now=clock())
    assert records(remove) == [EventType.TASK_RELEASED, EventType.AGENT_REMOVED]


def test_failure_after_an_action_leaves_neither_state_nor_event(database, clock, scene, last_event):
    muse, goal, _ = scene
    before = last_event()
    with pytest.raises(RuntimeError), database.transaction() as session:
        tasks.add(session, goal.id, "Find food", agent=muse, now=clock())
        raise RuntimeError
    with database.transaction() as session:
        assert session.scalars(select(Task.title)).all() == ["Find lodging"]
    assert last_event() == before


@pytest.mark.parametrize(
    "action",
    [
        lambda s, muse, goal, task, now: updates.post(s, muse, goal.id, " ", now=now),
        lambda s, muse, goal, task, now: tasks.finish(s, muse, task.id, "done", "Hostel", now=now),
        lambda s, muse, goal, task, now: approvals.propose_decision(s, muse, goal.id, "Train", "", now=now),
        lambda s, muse, goal, task, now: approvals.ask_owner(s, muse, goal.id, "Day?", ["a", ""], now=now),
        lambda s, muse, goal, task, now: goals.update(s, goal.id, **NO_TITLE, now=now),
    ],
)
def test_refused_actions_change_nothing(database, clock, scene, last_event, action):
    before = last_event()
    with pytest.raises(NightshiftError), database.transaction() as session:
        action(session, *scene, clock())
    assert last_event() == before
    with database.transaction() as session:
        assert session.get_one(Goal, scene[1].id).title == "Plan a trip"


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE events SET type = 'x'",
        "DELETE FROM events",
        "TRUNCATE events",
        "TRUNCATE goals CASCADE",
        "INSERT INTO events OVERRIDING SYSTEM VALUE SELECT * FROM events ON CONFLICT (id) DO UPDATE SET type = 'x'",
    ],
)
def test_database_refuses_to_change_events(database, scene, statement):
    with pytest.raises(DBAPIError, match="append-only"), database.transaction() as session:
        session.execute(text(statement))


@pytest.mark.parametrize("statement", [update(Event).values(type="x"), delete(Event)])
def test_orm_bulk_statements_cannot_change_events(database, scene, statement):
    with pytest.raises(DBAPIError, match="append-only"), database.transaction() as session:
        session.execute(statement)


def test_orm_objects_cannot_change_events(database, scene):
    with pytest.raises(DBAPIError, match="append-only"), database.transaction() as session:
        session.scalars(select(Event).limit(1)).one().type = "x"
    with pytest.raises(DBAPIError, match="append-only"), database.transaction() as session:
        session.delete(session.scalars(select(Event).limit(1)).one())


def test_goal_with_history_cannot_be_deleted(database, scene):
    with pytest.raises(DBAPIError, match="foreign key"), database.transaction() as session:
        session.execute(delete(Goal))
