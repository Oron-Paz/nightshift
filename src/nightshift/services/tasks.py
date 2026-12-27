from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from nightshift import limits
from nightshift.clock import format_time
from nightshift.errors import Conflict, Invalid, NotFound
from nightshift.models import Activity, Agent, EventType, Task, TaskStatus
from nightshift.quoting import UNTRUSTED_NOTICE, quote, quote_owner
from nightshift.services import access, events, preferences, previews, validation

OPEN_TASKS_IN_ERRORS = 5
TITLE_CHARS_IN_ERRORS = 80


def add(
    session: Session, goal_id: UUID, title: str, details: str = "", *, agent: Agent | None = None, now: datetime
) -> Task:
    if agent:
        access.lock_for_agent_write(session, agent, goal_id)
        _check_unfinished_limit(session, goal_id)
    else:
        access.lock_goal(session, goal_id)
    task = Task(
        goal_id=goal_id,
        title=validation.text(title, "Title", limits.TITLE),
        details=validation.text(details, "Details", limits.DETAILS, required=False),
        created_by=agent.id if agent else None,
        created_at=now,
    )
    session.add(task)
    session.flush()
    events.record(session, goal_id, EventType.TASK_ADDED, _payload(task, details=task.details), now=now, agent=agent)
    return task


def claim(
    session: Session,
    agent: Agent,
    task_id: UUID,
    lease_minutes: int = limits.DEFAULT_LEASE_MINUTES,
    *,
    now: datetime,
) -> Task:
    if not 1 <= lease_minutes <= limits.MAX_LEASE_MINUTES:
        raise Invalid(f"lease_minutes must be between 1 and {limits.MAX_LEASE_MINUTES}.")
    task = _lock_task(session, agent, task_id)
    if task.status in (TaskStatus.DONE, TaskStatus.CANCELLED):
        raise Conflict(f"That task is already {task.status}. {open_tasks_hint(session, task.goal_id, now=now)}")

    expires_at = now + timedelta(minutes=lease_minutes)
    event = EventType.TASK_CLAIMED
    if is_held(task, now=now):
        if task.claimed_by != agent.id:
            raise Conflict(
                f"Already claimed by {_holder_name(session, task)} until {format_time(_lease(task))}. "
                f"{open_tasks_hint(session, task.goal_id, now=now)}"
            )
        event = EventType.TASK_CLAIM_RENEWED
    else:
        _check_held_limit(session, agent, task.goal_id, now=now)
    if task.status == TaskStatus.CLAIMED and event == EventType.TASK_CLAIMED:
        payload = _payload(task, holder=_holder_name(session, task), expired_at=_lease(task).isoformat())
        events.record(session, task.goal_id, EventType.LEASE_EXPIRED, payload, now=now, system=True)

    task.status = TaskStatus.CLAIMED
    task.claimed_by = agent.id
    task.lease_expires_at = expires_at
    payload = _payload(task, lease_expires_at=expires_at.isoformat())
    events.record(session, task.goal_id, event, payload, now=now, agent=agent)
    return task


def finish(
    session: Session,
    agent: Agent,
    task_id: UUID,
    outcome: Literal["done", "release"],
    result: str = "",
    *,
    now: datetime,
) -> Task:
    if outcome not in ("done", "release"):
        raise Invalid('outcome must be "done" or "release".')
    result = validation.text(result, "Result", limits.RESULT, required=False)
    task = _lock_task(session, agent, task_id)
    if task.status in (TaskStatus.DONE, TaskStatus.CANCELLED):
        raise Conflict(f"That task is already {task.status}. {open_tasks_hint(session, task.goal_id, now=now)}")
    if task.status == TaskStatus.OPEN:
        raise Conflict("You don't hold that task. Call claim_task first.")
    if task.claimed_by != agent.id:
        raise Conflict(
            f"You don't hold that task. {_holder_name(session, task)} claimed it. "
            "Share what you found with post_update instead."
        )

    if outcome == "done":
        if not result:
            raise Invalid("Include a result, so other agents can use what you found.")
        task.status = TaskStatus.DONE
        task.result = result
    else:
        task.status = TaskStatus.OPEN
        task.claimed_by = None
    task.lease_expires_at = None
    session.execute(delete(Activity).where(Activity.agent_id == agent.id))
    event = EventType.TASK_DONE if outcome == "done" else EventType.TASK_RELEASED
    events.record(session, task.goal_id, event, _payload(task, result=result), now=now, agent=agent)
    previews.ask(session, result, now=now)
    return task


def cancel(session: Session, task_id: UUID, *, now: datetime) -> Task:
    task = session.get(Task, task_id)
    if task is None:
        raise NotFound("No such task.")
    access.lock_goal(session, task.goal_id)
    session.refresh(task)
    if task.status in (TaskStatus.DONE, TaskStatus.CANCELLED):
        raise Conflict(f"That task is already {task.status}.")
    task.status = TaskStatus.CANCELLED
    task.claimed_by = None
    task.lease_expires_at = None
    events.record(session, task.goal_id, EventType.TASK_CANCELLED, _payload(task), now=now)
    return task


def release_all(session: Session, goal_id: UUID, agent: Agent, *, now: datetime) -> None:
    held = session.scalars(
        select(Task)
        .where(Task.goal_id == goal_id, Task.claimed_by == agent.id, Task.status == TaskStatus.CLAIMED)
        .order_by(Task.created_at, Task.id)
        .execution_options(populate_existing=True)
    )
    for task in held.all():
        task.status = TaskStatus.OPEN
        task.claimed_by = None
        task.lease_expires_at = None
        events.record(session, goal_id, EventType.TASK_RELEASED, _payload(task, holder=agent.name), now=now)


def list_for_goal(session: Session, goal_id: UUID) -> list[Task]:
    return list(session.scalars(select(Task).where(Task.goal_id == goal_id).order_by(Task.created_at, Task.id)))


def is_held(task: Task, *, now: datetime) -> bool:
    return task.status == TaskStatus.CLAIMED and _lease(task) > now


def is_claimable(task: Task, *, now: datetime) -> bool:
    return task.status == TaskStatus.OPEN or (task.status == TaskStatus.CLAIMED and not is_held(task, now=now))


def open_tasks_hint(session: Session, goal_id: UUID, *, now: datetime) -> str:
    claimable = [task for task in list_for_goal(session, goal_id) if is_claimable(task, now=now)]
    if not claimable:
        return "There are no open tasks right now. You can add one with add_task."
    listed = "; ".join(
        f"{(quote if task.created_by else quote_owner)(task.title, TITLE_CHARS_IN_ERRORS)} (task_id: {task.id})"
        for task in claimable[:OPEN_TASKS_IN_ERRORS]
    )
    return f"Open tasks: {listed}. {UNTRUSTED_NOTICE}"


def _check_unfinished_limit(session: Session, goal_id: UUID) -> None:
    unfinished = session.scalar(
        select(func.count()).where(Task.goal_id == goal_id, Task.status.in_((TaskStatus.OPEN, TaskStatus.CLAIMED)))
    )
    if unfinished and unfinished >= limits.UNFINISHED_TASKS_PER_GOAL:
        raise Conflict(f"This goal already has {unfinished} unfinished tasks. Finish some before adding more.")


def _check_held_limit(session: Session, agent: Agent, goal_id: UUID, *, now: datetime) -> None:
    held = session.scalar(
        select(func.count()).where(
            Task.goal_id == goal_id,
            Task.claimed_by == agent.id,
            Task.status == TaskStatus.CLAIMED,
            Task.lease_expires_at > now,
        )
    )
    if held and held >= preferences.get(session).tasks_per_agent:
        raise Conflict(f"You already hold {held} tasks on this goal. Finish or release one before claiming another.")


def _lock_task(session: Session, agent: Agent, task_id: UUID) -> Task:
    task = session.get(Task, task_id)
    if task is None:
        raise NotFound(access.TASK_NOT_FOUND)
    access.lock_for_agent_write(session, agent, task.goal_id, message=access.TASK_NOT_FOUND)
    session.refresh(task)
    return task


def _lease(task: Task) -> datetime:
    assert task.lease_expires_at is not None
    return task.lease_expires_at.astimezone(UTC)


def _holder_name(session: Session, task: Task) -> str:
    holder = session.get(Agent, task.claimed_by) if task.claimed_by else None
    return holder.name if holder else "nobody"


def _payload(task: Task, **extra: Any) -> dict[str, Any]:
    return {"task_id": str(task.id), "title": task.title, **extra}
