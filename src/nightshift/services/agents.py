import hashlib
import secrets
from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from nightshift import limits
from nightshift.errors import Conflict, NotFound
from nightshift.models import Agent, GoalAgent, Invite, OAuthGrant, Wakeup
from nightshift.services import access, tasks, validation

LAST_SEEN_PRECISION = timedelta(seconds=30)


def hash_secret(secret: str) -> str:
    return hashlib.sha256(secret.encode(errors="surrogatepass")).hexdigest()


def new_token() -> str:
    return f"ns_{secrets.token_urlsafe(32)}"


def create(session: Session, name: str, kind: str, *, now: datetime) -> tuple[Agent, str]:
    name = " ".join(validation.text(name, "Name", limits.NAME).split())
    token = new_token()
    agent = Agent(
        name=name,
        kind=validation.text(kind, "Kind", limits.NAME),
        token_hash=hash_secret(token),
        created_at=now,
    )
    try:
        with session.begin_nested():
            _free_revoked_name(session, name)
            session.add(agent)
    except IntegrityError as error:
        raise Conflict(f"An agent named {name} already exists. Pick another name.") from error
    return agent, token


def free_name(session: Session, wanted: str) -> str:
    """The name itself, or the name with the first number no active agent uses."""
    taken = set(session.scalars(select(Agent.name).where(Agent.revoked_at.is_(None))))
    name, number = wanted, 2
    while name in taken:
        name, number = f"{wanted} {number}", number + 1
    return name


def _free_revoked_name(session: Session, name: str) -> None:
    holder = session.scalar(select(Agent).where(Agent.name == name, Agent.revoked_at.is_not(None)))
    if holder is None:
        return
    taken = set(session.scalars(select(Agent.name)))
    former = f"{name} (revoked)"
    number = 2
    while former in taken:
        former = f"{name} (revoked {number})"
        number += 1
    holder.name = former
    session.flush()


def get(session: Session, agent_id: UUID) -> Agent:
    agent = session.get(Agent, agent_id)
    if agent is None:
        raise NotFound("No such agent.")
    return agent


def list_all(session: Session) -> list[Agent]:
    return list(session.scalars(select(Agent).order_by(Agent.revoked_at.is_not(None), Agent.name)))


def authenticate(session: Session, token: str, *, now: datetime) -> Agent | None:
    agent = session.scalar(select(Agent).where(Agent.token_hash == hash_secret(token), Agent.revoked_at.is_(None)))
    if agent:
        mark_seen(agent, now=now)
    return agent


def mark_seen(agent: Agent, *, now: datetime) -> None:
    if agent.last_seen_at is None or now - agent.last_seen_at > LAST_SEEN_PRECISION:
        agent.last_seen_at = now


def rotate_token(session: Session, agent_id: UUID) -> tuple[Agent, str]:
    agent = get(session, agent_id)
    if agent.revoked_at:
        raise Conflict("This agent is revoked. Create a new one instead.")
    token = replace_token(session, agent)
    session.execute(delete(Invite).where(Invite.agent_id == agent.id))
    return agent, token


def replace_token(session: Session, agent: Agent) -> str:
    """End every connection this agent has, and return the only key that works from now on."""
    token = new_token()
    agent.token_hash = hash_secret(token)
    agent.last_seen_at = None
    session.execute(delete(OAuthGrant).where(OAuthGrant.agent_id == agent.id))
    return token


def revoke(session: Session, agent_id: UUID, *, now: datetime) -> Agent:
    agent = get(session, agent_id)
    goal_ids = session.scalars(
        select(GoalAgent.goal_id).where(GoalAgent.agent_id == agent_id).order_by(GoalAgent.goal_id)
    )
    for goal_id in goal_ids.all():
        access.lock_goal(session, goal_id)
        tasks.release_all(session, goal_id, agent, now=now)
    agent.revoked_at = agent.revoked_at or now
    session.execute(delete(Invite).where(Invite.agent_id == agent.id))
    session.execute(delete(Wakeup).where(Wakeup.agent_id == agent.id))
    session.execute(delete(OAuthGrant).where(OAuthGrant.agent_id == agent.id))
    return agent
