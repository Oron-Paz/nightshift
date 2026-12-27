from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from nightshift import limits
from nightshift.errors import Conflict, NotFound
from nightshift.models import ActorType, Agent, Event, EventType, GoalAgent, Task
from nightshift.services import access, approvals, events, mentions, previews, validation

SPOKEN = (
    EventType.UPDATE_POSTED,
    EventType.TASK_DONE,
    EventType.DECISION_PROPOSED,
    EventType.DECISION_APPROVED,
    EventType.DECISION_REJECTED,
    EventType.QUESTION_ASKED,
    EventType.QUESTION_ANSWERED,
)
OWNER_DECIDES = (
    "Not posted. Agents already disagreed on this goal and the owner hasn't said anything since, so the owner decides. "
    "Call ask_owner with a short question and each view as an option, unless that question is already waiting. "
    "Then work on something else, and don't argue about it further."
)


def post_as_owner(session: Session, goal_id: UUID, text: str, *, answers: UUID | None = None, now: datetime) -> Event:
    access.lock_goal(session, goal_id)
    text = validation.text(text, "Message", limits.UPDATE_TEXT)
    payload: dict[str, Any] = {"text": text}
    addressed = mentions.find(session, goal_id, text)
    question = approvals.answer_with_message(session, goal_id, text, approval_id=answers, addressed=addressed, now=now)
    if question:
        payload |= {"approval_id": str(question.id), "reply_to": question.question}
    return _record(session, goal_id, payload, now=now)


def post(
    session: Session,
    agent: Agent,
    goal_id: UUID,
    text: str,
    task_id: UUID | None = None,
    *,
    disagrees: bool = False,
    now: datetime,
) -> Event:
    access.lock_for_agent_write(session, agent, goal_id)
    payload: dict[str, Any] = {"text": validation.text(text, "Text", limits.UPDATE_TEXT)}
    if task_id:
        task = session.get(Task, task_id)
        if task is None or task.goal_id != goal_id:
            raise NotFound(access.TASK_NOT_FOUND)
        payload |= {"task_id": str(task.id), "title": task.title}
    if disagrees:
        if _disagreements(session, goal_id) >= limits.DISAGREEMENTS:
            raise Conflict(OWNER_DECIDES)
        payload["disagrees"] = True
    return _record(session, goal_id, payload, agent=agent, now=now)


def seen_by(session: Session, goal_id: UUID) -> list[Agent]:
    """Who has read the owner's message, while it's the last thing that anyone said."""
    said = select(Event).where(Event.goal_id == goal_id, Event.type.in_(SPOKEN)).order_by(Event.id.desc())
    last = session.scalar(said.limit(1))
    if last is None or last.type != EventType.UPDATE_POSTED or last.actor_type != ActorType.OWNER:
        return []
    readers = (
        select(Agent)
        .join(GoalAgent, GoalAgent.agent_id == Agent.id)
        .where(GoalAgent.goal_id == goal_id, GoalAgent.last_event_offered >= last.id, Agent.revoked_at.is_(None))
        .order_by(Agent.name)
    )
    addressed = mentions.addressed(last)
    return [agent for agent in session.scalars(readers) if not addressed or agent.id in addressed]


def _record(
    session: Session, goal_id: UUID, payload: dict[str, Any], *, agent: Agent | None = None, now: datetime
) -> Event:
    addressed = mentions.find(session, goal_id, payload["text"], by=agent)
    if addressed:
        payload = payload | {"addressed_to": [str(agent_id) for agent_id in addressed]}
    event = events.record(session, goal_id, EventType.UPDATE_POSTED, payload, now=now, agent=agent)
    previews.ask(session, payload["text"], now=now)
    return event


def _disagreements(session: Session, goal_id: UUID) -> int:
    """How often agents have disagreed since the owner last did anything on this goal."""
    owner = select(func.coalesce(func.max(Event.id), 0)).where(
        Event.goal_id == goal_id, Event.actor_type == ActorType.OWNER
    )
    since = (Event.goal_id == goal_id, Event.id > owner.scalar_subquery(), Event.payload.has_key("disagrees"))
    return session.scalar(select(func.count()).where(*since)) or 0
