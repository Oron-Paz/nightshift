from datetime import datetime
from uuid import UUID

from sqlalchemy.orm import Session

from nightshift import limits
from nightshift.errors import NotFound
from nightshift.models import Agent, EventType, Task
from nightshift.services import access, events, previews, validation


def post_as_owner(session: Session, goal_id: UUID, text: str, *, now: datetime) -> None:
    access.lock_goal(session, goal_id)
    payload = {"text": validation.text(text, "Message", limits.UPDATE_TEXT)}
    events.record(session, goal_id, EventType.UPDATE_POSTED, payload, now=now)
    previews.ask(session, payload["text"], now=now)


def post(
    session: Session, agent: Agent, goal_id: UUID, text: str, task_id: UUID | None = None, *, now: datetime
) -> None:
    access.lock_for_agent_write(session, agent, goal_id)
    payload = {"text": validation.text(text, "Text", limits.UPDATE_TEXT)}
    if task_id:
        task = session.get(Task, task_id)
        if task is None or task.goal_id != goal_id:
            raise NotFound(access.TASK_NOT_FOUND)
        payload |= {"task_id": str(task.id), "title": task.title}
    events.record(session, goal_id, EventType.UPDATE_POSTED, payload, now=now, agent=agent)
    previews.ask(session, payload["text"], now=now)
