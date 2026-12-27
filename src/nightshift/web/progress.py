from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy.orm import Session

from nightshift.models import Agent, Event, Goal, Task, TaskStatus
from nightshift.services import activity, events, goals, tasks
from nightshift.web import timeline

LATEST_SHOWN = 6
EVENTS_SEARCHED = 60


@dataclass(frozen=True)
class Progress:
    goal: Goal
    waiting: int
    held: list[Task]
    ready: int
    done: int
    total: int
    members: list[Agent]
    doing: list[activity.Line]
    last_active: datetime


def of_goal(session: Session, goal: Goal, waiting: int, *, now: datetime) -> Progress:
    counted = [task for task in tasks.list_for_goal(session, goal.id) if task.status != TaskStatus.CANCELLED]
    return Progress(
        goal=goal,
        waiting=waiting,
        held=[task for task in counted if tasks.is_held(task, now=now)],
        ready=sum(tasks.is_claimable(task, now=now) for task in counted),
        done=sum(task.status == TaskStatus.DONE for task in counted),
        total=len(counted),
        members=goals.members(session, goal.id),
        doing=list(activity.lines(session, goal.id, now=now).values()),
        last_active=events.timeline(session, goal.id, limit=1)[0].created_at,
    )


def latest(recent: Iterable[Event], names: Mapping[UUID, str]) -> list[timeline.Entry]:
    return [entry for entry in timeline.entries(recent, names) if entry.is_message][:LATEST_SHOWN]
