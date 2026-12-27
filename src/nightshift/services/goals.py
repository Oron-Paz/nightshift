from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from nightshift import limits
from nightshift.errors import Conflict, NotFound
from nightshift.models import Agent, DecisionPolicy, EventType, Goal, GoalAgent, GoalStatus
from nightshift.services import access, agents, events, tasks, validation


def create(
    session: Session,
    *,
    title: str,
    definition_of_done: str,
    constraints: str = "",
    deadline: datetime | None = None,
    decision_policy: DecisionPolicy = DecisionPolicy.OWNER,
    agent_ids: list[UUID] | None = None,
    now: datetime,
) -> Goal:
    goal = Goal(
        title=validation.text(title, "Title", limits.TITLE),
        definition_of_done=validation.text(definition_of_done, "Definition of done", limits.DEFINITION_OF_DONE),
        constraints=validation.text(constraints, "Constraints", limits.CONSTRAINTS, required=False),
        deadline=_utc(deadline),
        decision_policy=decision_policy,
        created_at=now,
    )
    session.add(goal)
    session.flush()
    events.record(session, goal.id, EventType.GOAL_CREATED, _snapshot(goal), now=now)
    for agent_id in agent_ids or []:
        add_agent(session, goal.id, agent_id, now=now)
    return goal


def get(session: Session, goal_id: UUID) -> Goal:
    goal = session.get(Goal, goal_id)
    if goal is None:
        raise NotFound(access.GOAL_NOT_FOUND)
    return goal


def list_all(session: Session) -> list[Goal]:
    return list(session.scalars(select(Goal).order_by(Goal.created_at.desc())))


def list_for_agent(session: Session, agent: Agent) -> list[Goal]:
    return list(
        session.scalars(
            select(Goal)
            .join(GoalAgent, GoalAgent.goal_id == Goal.id)
            .where(GoalAgent.agent_id == agent.id, Goal.status == GoalStatus.ACTIVE)
            .order_by(Goal.created_at, Goal.id)
        )
    )


def update(
    session: Session,
    goal_id: UUID,
    *,
    title: str,
    definition_of_done: str,
    constraints: str,
    deadline: datetime | None,
    decision_policy: DecisionPolicy,
    now: datetime,
) -> Goal:
    goal = access.lock_goal(session, goal_id)
    before = _snapshot(goal)
    goal.title = validation.text(title, "Title", limits.TITLE)
    goal.definition_of_done = validation.text(definition_of_done, "Definition of done", limits.DEFINITION_OF_DONE)
    goal.constraints = validation.text(constraints, "Constraints", limits.CONSTRAINTS, required=False)
    goal.deadline = _utc(deadline)
    goal.decision_policy = decision_policy
    changes = {field: value for field, value in _snapshot(goal).items() if value != before[field]}
    if changes:
        events.record(session, goal.id, EventType.GOAL_UPDATED, changes, now=now)
    return goal


def set_status(session: Session, goal_id: UUID, status: GoalStatus, *, now: datetime) -> Goal:
    goal = access.lock_goal(session, goal_id)
    if goal.status != status:
        events.record(session, goal.id, EventType.GOAL_STATUS_CHANGED, {"from": goal.status, "to": status}, now=now)
        goal.status = status
    return goal


def members(session: Session, goal_id: UUID) -> list[Agent]:
    return list(
        session.scalars(
            select(Agent)
            .join(GoalAgent, GoalAgent.agent_id == Agent.id)
            .where(GoalAgent.goal_id == goal_id)
            .order_by(Agent.name)
        )
    )


def add_agent(session: Session, goal_id: UUID, agent_id: UUID, *, now: datetime) -> None:
    access.lock_goal(session, goal_id)
    agent = agents.get(session, agent_id)
    if agent.revoked_at:
        raise Conflict(f"{agent.name} is revoked and can't be added to a goal.")
    if session.get(GoalAgent, (goal_id, agent_id)) is None:
        session.add(GoalAgent(goal_id=goal_id, agent_id=agent_id, last_event_seen=0, last_event_offered=0))
        events.record(session, goal_id, EventType.AGENT_ADDED, {"agent": agent.name}, now=now)


def remove_agent(session: Session, goal_id: UUID, agent_id: UUID, *, now: datetime) -> None:
    access.lock_goal(session, goal_id)
    member = session.get(GoalAgent, (goal_id, agent_id))
    if member is None:
        raise NotFound("That agent isn't on this goal.")
    agent = agents.get(session, agent_id)
    tasks.release_all(session, goal_id, agent, now=now)
    session.delete(member)
    events.record(session, goal_id, EventType.AGENT_REMOVED, {"agent": agent.name}, now=now)


def _utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _snapshot(goal: Goal) -> dict[str, str | None]:
    deadline = _utc(goal.deadline)
    return {
        "title": goal.title,
        "definition_of_done": goal.definition_of_done,
        "constraints": goal.constraints,
        "deadline": deadline.isoformat() if deadline else None,
        "decision_policy": str(goal.decision_policy),
    }
