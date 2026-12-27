from datetime import datetime
from uuid import UUID

from sqlalchemy import and_, delete, or_, select, update
from sqlalchemy.orm import Session

from nightshift import limits
from nightshift.errors import NotFound
from nightshift.models import (
    Activity,
    ActorType,
    Agent,
    Event,
    EventType,
    Goal,
    GoalAgent,
    GoalStatus,
    Task,
    Wait,
    WaitStatus,
)
from nightshift.services import activity, goals, tasks, wakeups

WAKING = (EventType.UPDATE_POSTED, EventType.TASK_DONE, EventType.TASK_RELEASED)
ALREADY_LISTENING = "You're already waiting for news in another chat or run. Stop here. That one will be told."
STILL_QUIET = (
    "Nothing new for days. If you still work on NightShift goals, call wait_for_news again. Otherwise stop here."
)


def start(session: Session, agent: Agent, *, held: bool = False, now: datetime) -> Wait:
    """Open a wait. It's already completed when there's news, or when the agent is listening somewhere else.

    A held wait lasts only as long as one call, so a newer call takes its place instead of being turned away.
    """
    session.execute(select(Agent.id).where(Agent.id == agent.id).with_for_update())
    session.execute(delete(Activity).where(Activity.agent_id == agent.id))
    session.execute(delete(Wait).where(Wait.agent_id == agent.id, Wait.created_at < now - limits.WAIT_KEPT))
    wait = Wait(agent_id=agent.id, status=WaitStatus.WORKING, created_at=now, last_polled_at=now, reply="", held=held)
    in_background = select(Wait.id).where(Wait.agent_id == agent.id, ~Wait.held, *wakeups.still_listening(now))
    if session.scalar(in_background.limit(1)):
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


def working(session: Session, goal: Goal, *, now: datetime) -> list[Agent]:
    """Members that just said what they're doing, or that called a moment ago and haven't gone back to waiting.

    With a task, they may be quiet for longer.
    """
    if goal.status != GoalStatus.ACTIVE:
        return []
    said = activity.lines(session, goal.id, now=now)
    listening = wakeups.listening(session, now=now)
    held = select(Task).where(Task.goal_id == goal.id)
    holders = {task.claimed_by for task in session.scalars(held) if tasks.is_held(task, now=now)}
    return [
        agent
        for agent in goals.members(session, goal.id)
        if agent.id in said
        or (
            agent.last_seen_at
            and not agent.revoked_at
            and agent.id not in listening
            and now - agent.last_seen_at < (limits.WORKING_ON_TASK_FOR if agent.id in holders else limits.WORKING_FOR)
            and not _gave_up_waiting(session, agent.id, since=agent.last_seen_at)
        )
    ]


def _gave_up_waiting(session: Session, agent_id: UUID, *, since: datetime) -> bool:
    ended = (Wait.status == WaitStatus.CANCELLED, Wait.finished_at >= since)
    return session.scalar(select(Wait.id).where(Wait.agent_id == agent_id, *ended).limit(1)) is not None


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
