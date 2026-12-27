from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from nightshift.models import Agent, GoalAgent, Invite, Wait
from nightshift.services import goals, wakeups

QUIET_AFTER = timedelta(minutes=10)


class Stage(StrEnum):
    WAITING = "waiting"
    INVITED = "invited"
    EXPIRED = "expired"
    JOINED = "joined"
    NO_GOAL = "no_goal"
    NOT_STARTED = "not_started"
    WORKING = "working"
    QUIET = "quiet"
    LISTENING = "listening"


UNCONNECTED = frozenset({Stage.WAITING, Stage.INVITED, Stage.EXPIRED})
UNSTARTED = UNCONNECTED | {Stage.JOINED, Stage.NO_GOAL, Stage.NOT_STARTED}


@dataclass(frozen=True)
class Connection:
    stage: Stage
    invite: Invite | None
    has_read: bool
    has_listened: bool

    @property
    def is_connected(self) -> bool:
        return self.stage not in UNCONNECTED

    @property
    def has_started(self) -> bool:
        return self.stage not in UNSTARTED


def of(session: Session, agent: Agent, *, now: datetime) -> Connection:
    invite = session.get(Invite, agent.id)
    signed_in = agent.last_seen_at is not None
    read = select(GoalAgent.goal_id).where(GoalAgent.agent_id == agent.id, GoalAgent.last_event_offered > 0).limit(1)
    listened = select(Wait.id).where(Wait.agent_id == agent.id).limit(1)
    has_read = signed_in and session.scalar(read) is not None
    return Connection(
        stage=_stage(session, agent, invite, has_read, now=now),
        invite=invite,
        has_read=has_read,
        has_listened=signed_in and session.scalar(listened) is not None,
    )


def by_agent(session: Session, everyone: list[Agent], *, now: datetime) -> dict[UUID, Connection]:
    return {agent.id: of(session, agent, now=now) for agent in everyone if not agent.revoked_at}


def _stage(session: Session, agent: Agent, invite: Invite | None, has_read: bool, *, now: datetime) -> Stage:
    if agent.last_seen_at is None:
        if invite is None:
            return Stage.WAITING
        if invite.used_at:
            return Stage.JOINED
        return Stage.INVITED if invite.expires_at > now else Stage.EXPIRED
    if not goals.list_for_agent(session, agent):
        return Stage.NO_GOAL
    if not has_read:
        return Stage.NOT_STARTED
    if agent.id in wakeups.listening(session, now=now):
        return Stage.LISTENING
    return Stage.QUIET if now - agent.last_seen_at > QUIET_AFTER else Stage.WORKING
