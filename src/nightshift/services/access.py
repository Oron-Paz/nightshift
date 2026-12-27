from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from nightshift.errors import Conflict, NotFound
from nightshift.models import Agent, Goal, GoalAgent, GoalStatus

GOAL_NOT_FOUND = "No such goal. Call get_brief without a goal_id to list your goals."
TASK_NOT_FOUND = "No such task. Call get_brief with a goal_id to see its tasks."


def membership(session: Session, agent: Agent, goal_id: UUID, *, message: str = GOAL_NOT_FOUND) -> GoalAgent:
    member = session.scalar(
        select(GoalAgent)
        .join(Agent, Agent.id == GoalAgent.agent_id)
        .where(GoalAgent.goal_id == goal_id, GoalAgent.agent_id == agent.id, Agent.revoked_at.is_(None))
        .execution_options(populate_existing=True)
    )
    if member is None:
        raise NotFound(message)
    return member


def lock_goal(session: Session, goal_id: UUID) -> Goal:
    goal = session.scalar(
        select(Goal).where(Goal.id == goal_id).with_for_update().execution_options(populate_existing=True)
    )
    if goal is None:
        raise NotFound(GOAL_NOT_FOUND)
    return goal


def require_active(goal: Goal) -> None:
    if goal.status != GoalStatus.ACTIVE:
        raise Conflict(f"This goal is {goal.status}, so it isn't accepting changes. Stop working on it for now.")


def lock_for_agent_write(session: Session, agent: Agent, goal_id: UUID, *, message: str = GOAL_NOT_FOUND) -> Goal:
    membership(session, agent, goal_id, message=message)
    goal = lock_goal(session, goal_id)
    member = membership(session, agent, goal_id, message=message)
    require_active(goal)
    member.last_event_seen = max(member.last_event_seen, member.last_event_offered)
    return goal
