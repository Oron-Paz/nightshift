from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from nightshift.clock import format_time
from nightshift.errors import NotFound
from nightshift.models import Agent, Event, EventType, Task, TaskStatus
from nightshift.quoting import UNTRUSTED_NOTICE, one_line, quote, quote_owner
from nightshift.services import access

NOTES_SHOWN = 3


def build_task(session: Session, agent: Agent, task_id: UUID) -> str:
    task = session.get(Task, task_id)
    if task is None:
        raise NotFound(access.TASK_NOT_FOUND)
    access.membership(session, agent, task.goal_id, message=access.TASK_NOT_FOUND)
    names = {agent_id: one_line(name) for agent_id, name in session.execute(select(Agent.id, Agent.name))}
    show = quote if task.created_by else quote_owner
    author = names[task.created_by] if task.created_by else "the owner"
    notes = session.scalars(
        select(Event)
        .where(
            Event.goal_id == task.goal_id,
            Event.type.in_([EventType.UPDATE_POSTED, EventType.TASK_RELEASED]),
            Event.actor_id.is_not(None),
            Event.payload["task_id"].astext == str(task.id),
        )
        .order_by(Event.id.desc())
        .limit(NOTES_SHOWN)
    ).all()
    lines = [
        UNTRUSTED_NOTICE,
        "",
        f"# Task {show(task.title)}",
        f"task_id: {task.id}, added by {author}",
        f"goal_id: {task.goal_id}",
        f"Status: {task.status}{_holder(task, names)}",
    ]
    if task.details:
        lines.append(f"Details: {show(task.details)}")
    if task.result:
        lines.append(f"Result: {quote(task.result)}")
    if notes:
        lines += ["", "## Latest notes, oldest first", *(_note(event, names) for event in reversed(notes))]
    return "\n".join(lines)


def _holder(task: Task, names: dict[UUID, str]) -> str:
    if task.claimed_by is None:
        return ""
    if task.status == TaskStatus.CLAIMED and task.lease_expires_at:
        return f" by {names[task.claimed_by]} until {format_time(task.lease_expires_at)}"
    return f" by {names[task.claimed_by]}"


def _note(event: Event, names: dict[UUID, str]) -> str:
    text = event.payload.get("text") or event.payload.get("result") or ""
    verb = "gave it up" if event.type == EventType.TASK_RELEASED else "posted"
    who = names[event.actor_id] if event.actor_id else "the owner"
    return f"- {format_time(event.created_at)}, {who} {verb}{': ' + quote(text) if text else ''}"
