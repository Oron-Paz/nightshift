from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from nightshift.errors import NotFound
from nightshift.models import ActorType, Agent, Event, EventType


def record(
    session: Session,
    goal_id: UUID,
    type: EventType,
    payload: dict[str, Any],
    *,
    now: datetime,
    agent: Agent | None = None,
    system: bool = False,
) -> None:
    actor = ActorType.SYSTEM if system else ActorType.AGENT if agent else ActorType.OWNER
    session.add(
        Event(
            goal_id=goal_id,
            actor_type=actor,
            actor_id=agent.id if agent else None,
            type=type,
            payload=payload,
            created_at=now,
        )
    )
    session.flush()


def get(session: Session, goal_id: UUID, event_id: int) -> Event:
    event = session.get(Event, event_id)
    if event is None or event.goal_id != goal_id:
        raise NotFound("That message doesn't exist.")
    return event


def recent(session: Session, *, limit: int = 100) -> list[Event]:
    return list(session.scalars(select(Event).order_by(Event.id.desc()).limit(limit)))


def timeline(session: Session, goal_id: UUID, *, before: int | None = None, limit: int = 100) -> list[Event]:
    query = select(Event).where(Event.goal_id == goal_id).order_by(Event.id.desc()).limit(limit)
    if before is not None:
        query = query.where(Event.id < before)
    return list(session.scalars(query))
