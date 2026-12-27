import re
from collections.abc import Sequence
from uuid import UUID

from sqlalchemy.orm import Session

from nightshift.models import Agent, Event
from nightshift.services import goals


def find(session: Session, goal_id: UUID, text: str, *, by: Agent | None = None) -> list[UUID]:
    """The members a message is for, in the order they're named. None named means it's for everyone."""
    members = [agent for agent in goals.members(session, goal_id) if not agent.revoked_at]
    named = _named(text, [agent.name for agent in members])
    by_name = {agent.name.casefold(): agent.id for agent in members}
    found = dict.fromkeys(by_name[name.casefold()] for name in named)
    return [agent_id for agent_id in found if by is None or agent_id != by.id]


def addressed(event: Event) -> list[UUID]:
    return [UUID(agent_id) for agent_id in event.payload.get("addressed_to", [])]


def _named(text: str, names: Sequence[str]) -> list[str]:
    if not names or "@" not in text:
        return []
    longest_first = "|".join(re.escape(name) for name in sorted(names, key=len, reverse=True))
    return re.findall(rf"(?<![\w@])@({longest_first})(?!\w)", text, re.IGNORECASE)
