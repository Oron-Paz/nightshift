import re
import secrets
from datetime import datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from nightshift import limits
from nightshift.errors import Conflict, Invalid
from nightshift.models import Agent, Invite
from nightshift.services import agents
from nightshift.services.agents import hash_secret

LETTERS = "abcdefghjkmnpqrstuvwxyz23456789"
GROUPS, GROUP_LENGTH = 5, 5
REFUSED = (
    "This code doesn't work. It was already used, it expired, or it was cancelled. "
    "Ask your owner for a new message from NightShift. If you never used the code yourself, tell your owner that too, "
    "because someone else may have."
)


def create(session: Session, agent_id: UUID, *, now: datetime) -> tuple[Invite, str]:
    """Make a code for this agent. It replaces the agent's last one, and only its hash is kept."""
    agent = _lock_agent(session, agent_id)
    if agent is None or agent.revoked_at:
        raise Conflict("This agent is revoked. Create a new one instead.")
    code = "-".join("".join(secrets.choice(LETTERS) for _ in range(GROUP_LENGTH)) for _ in range(GROUPS))
    invite = session.merge(
        Invite(agent_id=agent.id, code_hash=_hash(code), expires_at=now + limits.INVITE_LIFETIME, used_at=None)
    )
    session.flush()
    return invite, code


def cancel(session: Session, agent_id: UUID) -> None:
    _lock_agent(session, agent_id)
    invite = session.get(Invite, agent_id, populate_existing=True)
    if invite and not invite.used_at:
        session.delete(invite)


def redeem(session: Session, code: str, *, now: datetime) -> tuple[Agent, str]:
    """Swap an unused code for the agent's own key. Every refusal reads the same, so guesses learn nothing."""
    query = select(Invite).where(Invite.code_hash == _hash(code))
    found = session.scalar(query)
    agent = _lock_agent(session, found.agent_id) if found else None
    invite = session.scalar(query.execution_options(populate_existing=True))
    if agent is None or agent.revoked_at or invite is None or invite.used_at or invite.expires_at <= now:
        raise Invalid(REFUSED)
    invite.used_at = now
    return agent, agents.replace_token(session, agent)


def _hash(code: str) -> str:
    return hash_secret(re.sub(r"[^a-z0-9]", "", code.lower()))


def _lock_agent(session: Session, agent_id: UUID) -> Agent | None:
    return session.scalar(
        select(Agent).where(Agent.id == agent_id).with_for_update().execution_options(populate_existing=True)
    )
