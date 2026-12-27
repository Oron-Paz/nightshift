import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

from pydantic import SecretStr
from sqlalchemy import ColumnElement, func, or_, select
from sqlalchemy.orm import Session

from nightshift import limits, outbound, vault
from nightshift.errors import Conflict, Invalid, NotFound
from nightshift.models import ActorType, Agent, Event, EventType, Goal, GoalAgent, GoalStatus, Wait, WaitStatus, Wakeup
from nightshift.services import agents, preferences

DAY = timedelta(days=1)
CLAUDE = "Claude Duet"
GROK = "Grok Bot"
CLAUDE_ADDRESS = re.compile(r"https://api\.anthropic\.com/v1/claude_code/routines/[\w-]+/fire", re.ASCII)
WRONG_CLAUDE_ADDRESS = (
    "That isn't a Fire URL. It starts with https://api.anthropic.com/v1/claude_code/routines/ and ends with /fire."
)
WRONG_ADDRESS = "Give the full https:// address of the webhook."


@dataclass(frozen=True)
class Ring:
    agent_id: UUID
    agent_name: str
    url: str
    sealed_key: str


def save(session: Session, agent_id: UUID, url: str, key: str, *, secret: SecretStr, now: datetime) -> Wakeup:
    agent = agents.get(session, agent_id)
    if agent.revoked_at or agent.kind not in (CLAUDE, GROK):
        raise Conflict("NightShift can't wake this agent.")
    url = url.strip()
    outbound.split_url(url, WRONG_ADDRESS)
    if agent.kind == CLAUDE and not CLAUDE_ADDRESS.fullmatch(url):
        raise Invalid(WRONG_CLAUDE_ADDRESS)
    sealed = vault.seal(secret, _checked_key(key))
    return session.merge(
        Wakeup(
            agent_id=agent.id,
            url=url,
            sealed_key=sealed,
            created_at=now,
            last_rung_at=None,
            last_problem=None,
            agent_wakes=0,
            agent_wakes_since=None,
        )
    )


def remove(session: Session, agent_id: UUID) -> None:
    if wakeup := session.get(Wakeup, agent_id):
        session.delete(wakeup)


def by_agent(session: Session) -> dict[UUID, Wakeup]:
    return {wakeup.agent_id: wakeup for wakeup in session.scalars(select(Wakeup))}


def start_for_goal(
    session: Session, goal_id: UUID, *, by: Agent | None = None, to: Sequence[UUID] = (), now: datetime
) -> list[Ring]:
    query = (
        select(Wakeup, Agent)
        .join(Agent, Agent.id == Wakeup.agent_id)
        .join(GoalAgent, GoalAgent.agent_id == Agent.id)
        .join(Goal, Goal.id == GoalAgent.goal_id)
        .where(Goal.id == goal_id, Goal.status == GoalStatus.ACTIVE, Agent.revoked_at.is_(None))
        .order_by(Agent.id)
        .with_for_update(of=Wakeup)
        .execution_options(populate_existing=True)
    )
    if by and is_looping(session, goal_id, now=now):
        return []
    if by:
        query = query.where(Agent.id != by.id)
    if to:
        query = query.where(Agent.id.in_(to))
    awake = listening(session, now=now)
    rings: list[Ring] = []
    for wakeup, agent in session.execute(query):
        if agent.id in awake or _just_rang(wakeup, now):
            continue
        if by is None or _spend_agent_wake(session, wakeup, now):
            rings.append(_start(wakeup, agent, now=now))
    return rings


def is_looping(session: Session, goal_id: UUID, *, now: datetime) -> bool:
    """Whether agents keep talking on a goal while nobody finishes a task and the owner says nothing."""
    progress = select(func.coalesce(func.max(Event.id), 0)).where(
        Event.goal_id == goal_id, or_(Event.type == EventType.TASK_DONE, Event.actor_type == ActorType.OWNER)
    )
    talk = select(func.count()).where(
        Event.goal_id == goal_id,
        Event.id > progress.scalar_subquery(),
        Event.actor_type == ActorType.AGENT,
        Event.type.in_((EventType.UPDATE_POSTED, EventType.TASK_RELEASED)),
        Event.created_at > now - limits.LOOP_WINDOW,
    )
    return (session.scalar(talk) or 0) >= limits.LOOP_MESSAGES


def start_for_agent(session: Session, agent_id: UUID, *, now: datetime) -> Ring:
    wakeup = session.get(Wakeup, agent_id)
    if wakeup is None:
        raise NotFound("This agent has no wake-up.")
    return _start(wakeup, agents.get(session, agent_id), now=now)


def finish(session: Session, ring: Ring, problem: str | None) -> None:
    wakeup = session.get(Wakeup, ring.agent_id)
    if wakeup and wakeup.sealed_key == ring.sealed_key:
        wakeup.last_problem = problem


def _start(wakeup: Wakeup, agent: Agent, *, now: datetime) -> Ring:
    wakeup.last_rung_at = now
    return Ring(agent.id, agent.name, wakeup.url, wakeup.sealed_key)


def agent_wakes_left(session: Session, agent_id: UUID, *, now: datetime) -> bool:
    since = now - DAY
    waits = select(func.count()).where(Wait.agent_id == agent_id, Wait.woken_by_agent, Wait.finished_at > since)
    wakeup = session.get(Wakeup, agent_id)
    rung = wakeup.agent_wakes if wakeup and wakeup.agent_wakes_since and wakeup.agent_wakes_since > since else 0
    return (session.scalar(waits) or 0) + rung < preferences.get(session).agent_wakes_per_day


def listening(session: Session, *, now: datetime) -> set[UUID]:
    return set(session.scalars(select(Wait.agent_id).where(*still_listening(now))))


def still_listening(now: datetime) -> tuple[ColumnElement[bool], ...]:
    return Wait.status == WaitStatus.WORKING, Wait.last_polled_at > now - limits.LISTENING_FOR


def _spend_agent_wake(session: Session, wakeup: Wakeup, now: datetime) -> bool:
    if not agent_wakes_left(session, wakeup.agent_id, now=now):
        return False
    if wakeup.agent_wakes_since is None or now - wakeup.agent_wakes_since >= DAY:
        wakeup.agent_wakes, wakeup.agent_wakes_since = 0, now
    wakeup.agent_wakes += 1
    return True


def _just_rang(wakeup: Wakeup, now: datetime) -> bool:
    return bool(wakeup.last_rung_at and not wakeup.last_problem and now - wakeup.last_rung_at < limits.WAKE_GAP)


def _checked_key(key: str) -> str:
    key = key.strip().removeprefix("Authorization:").strip().removeprefix("Bearer ").strip()
    if not key or len(key) > limits.WAKE_KEY or not key.isascii() or not key.isprintable() or " " in key:
        raise Invalid("Paste the key exactly as it was shown.")
    return key
