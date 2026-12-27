from datetime import datetime
from uuid import UUID

from sqlalchemy import and_, delete, or_, select, update
from sqlalchemy.orm import Session

from nightshift import limits
from nightshift.errors import NotFound
from nightshift.models import ActorType, Agent, Event, EventType, Goal, GoalAgent, GoalStatus, Wait, WaitStatus
from nightshift.services import wakeups

WAKING = (EventType.UPDATE_POSTED, EventType.TASK_DONE, EventType.TASK_RELEASED)
ALREADY_LISTENING = "You're already waiting for news in another chat or run. Stop here. That one will be told."
STILL_QUIET = (
    "Nothing new for days. If you still work on NightShift goals, call wait_for_news again. Otherwise stop here."
)


def start(session: Session, agent: Agent, *, now: datetime) -> Wait:
    """Open a wait. It's already completed when there's news, or when the agent is listening somewhere else."""
    session.execute(select(Agent.id).where(Agent.id == agent.id).with_for_update())
    session.execute(delete(Wait).where(Wait.agent_id == agent.id, Wait.created_at < now - limits.WAIT_KEPT))
    wait = Wait(agent_id=agent.id, status=WaitStatus.WORKING, created_at=now, last_polled_at=now, reply="")
    if agent.id in wakeups.listening(session, now=now):
        _complete(wait, ALREADY_LISTENING, now=now)
    else:
        abandoned = update(Wait).where(Wait.agent_id == agent.id, Wait.status == WaitStatus.WORKING)
        session.execute(abandoned.values(status=WaitStatus.CANCELLED, finished_at=now))
        _check(session, agent, wait, now=now)
    session.add(wait)
    session.flush()
    return wait


def poll(session: Session, agent: Agent, wait_id: UUID, *, now: datetime) -> Wait:
    wait = _locked(session, agent, wait_id)
    if wait.status == WaitStatus.WORKING:
        wait.last_polled_at = now
        _check(session, agent, wait, now=now)
    return wait


def cancel(session: Session, agent: Agent, wait_id: UUID, *, now: datetime) -> Wait:
    wait = _locked(session, agent, wait_id)
    if wait.status == WaitStatus.WORKING:
        wait.status, wait.finished_at = WaitStatus.CANCELLED, now
    return wait


def _locked(session: Session, agent: Agent, wait_id: UUID) -> Wait:
    wait = session.scalar(select(Wait).where(Wait.id == wait_id, Wait.agent_id == agent.id).with_for_update())
    if wait is None:
        raise NotFound("No such wait.")
    return wait


def _check(session: Session, agent: Agent, wait: Wait, *, now: datetime) -> None:
    from_owner, from_agents = _news(session, agent)
    if from_agents and not wakeups.agent_wakes_left(session, agent.id, now=now):
        from_agents = set()
    from_agents = {goal_id for goal_id in from_agents if not wakeups.is_looping(session, goal_id, now=now)}
    if found := from_owner | from_agents:
        listed = ", ".join(sorted(map(str, found)))
        _complete(wait, f"Something is new. Call get_brief with goal_id {listed} and act on it.", now=now)
        wait.woken_by_agent = not from_owner
    elif now - wait.created_at >= limits.LONGEST_WAIT:
        _complete(wait, STILL_QUIET, now=now)


def _complete(wait: Wait, reply: str, *, now: datetime) -> None:
    wait.status, wait.reply, wait.finished_at = WaitStatus.COMPLETED, reply, now


def _news(session: Session, agent: Agent) -> tuple[set[UUID], set[UUID]]:
    by_owner = Event.actor_type == ActorType.OWNER
    by_others = and_(
        Event.actor_type == ActorType.AGENT, Event.actor_id != agent.id, Event.type.in_([kind.value for kind in WAKING])
    )
    found = session.execute(
        select(Event.goal_id, by_owner)
        .join(Goal, Goal.id == Event.goal_id)
        .join(GoalAgent, and_(GoalAgent.goal_id == Goal.id, GoalAgent.agent_id == agent.id))
        .where(Goal.status == GoalStatus.ACTIVE, Event.id > GoalAgent.last_event_offered, or_(by_owner, by_others))
        .distinct()
    ).all()
    return {goal for goal, owner in found if owner}, {goal for goal, owner in found if not owner}
