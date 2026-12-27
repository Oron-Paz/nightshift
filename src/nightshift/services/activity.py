import re
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import urlsplit, urlunsplit
from uuid import UUID

from sqlalchemy import and_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from nightshift import limits
from nightshift.errors import Conflict, Invalid, NotFound
from nightshift.models import Activity, Agent, Goal, GoalAgent, GoalStatus, Task
from nightshift.quoting import one_line
from nightshift.services import access, tasks, validation

HOST = re.compile(r"localhost|(?:[a-z0-9-]+\.)+[a-z0-9-]+")


@dataclass(frozen=True)
class Line:
    """What an agent says it's doing at the moment."""

    agent_id: UUID
    text: str
    page: str | None
    task: Task | None
    said_at: datetime

    @property
    def site(self) -> str | None:
        return urlsplit(self.page).hostname if self.page else None

    @property
    def link(self) -> str | None:
        return self.page if self.page and self.page.startswith("https://") else None


def show(
    session: Session,
    agent: Agent,
    goal_id: UUID,
    doing: str,
    *,
    page: str | None = None,
    task_id: UUID | None = None,
    now: datetime,
) -> None:
    """Replace what the agent said before. This is neither an event nor news, so it takes no goal lock."""
    access.membership(session, agent, goal_id)
    access.require_active(session.get_one(Goal, goal_id))
    if task_id:
        task = session.get(Task, task_id)
        if task is None or task.goal_id != goal_id:
            raise NotFound(access.TASK_NOT_FOUND)
        if task.claimed_by != agent.id or not tasks.is_held(task, now=now):
            raise Conflict("You don't hold that task. Call claim_task first, or leave out the task_id.")
    line = {
        "goal_id": goal_id,
        "task_id": task_id,
        "text": validation.text(one_line(doing), "What you're doing", limits.DOING),
        "page": _address(page) if page else None,
        "said_at": now,
    }
    added = insert(Activity).values(agent_id=agent.id, **line)
    session.execute(added.on_conflict_do_update(index_elements=[Activity.agent_id], set_=line))


def lines(session: Session, goal_id: UUID, *, now: datetime) -> dict[UUID, Line]:
    """What the goal's agents are doing, newest first. A line about a task goes away when the agent stops holding it."""
    found = session.execute(
        select(Activity, Task)
        .join(GoalAgent, and_(GoalAgent.goal_id == Activity.goal_id, GoalAgent.agent_id == Activity.agent_id))
        .join(Goal, Goal.id == Activity.goal_id)
        .join(Agent, Agent.id == Activity.agent_id)
        .outerjoin(Task, Task.id == Activity.task_id)
        .where(
            Goal.id == goal_id,
            Goal.status == GoalStatus.ACTIVE,
            Agent.revoked_at.is_(None),
            Activity.said_at > now - limits.DOING_SHOWN_FOR,
        )
        .order_by(Activity.said_at.desc())
    )
    return {
        said.agent_id: Line(said.agent_id, said.text, said.page, task, said.said_at)
        for said, task in found
        if task is None or (task.claimed_by == said.agent_id and tasks.is_held(task, now=now))
    }


def _address(page: str) -> str:
    """The page's address, rebuilt so that the host the owner sees is the one the browser opens."""
    page = validation.text(page, "page", limits.PAGE)
    try:
        parts = urlsplit(page if "://" in page else f"https://{page}")
        host = (parts.hostname or "").encode("idna").decode()
        port = f":{parts.port}" if parts.port else ""
    except ValueError:
        host = port = ""
        parts = urlsplit("")
    if parts.scheme not in ("http", "https") or "@" in parts.netloc or not HOST.fullmatch(host):
        raise Invalid("page must be a web address, such as https://www.example.com/rooms. Or leave it out.")
    return urlunsplit((parts.scheme, host + port, parts.path, parts.query, parts.fragment))
