from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy.orm import Session

from nightshift.models import Decision, Event, EventType
from nightshift.services import visits

LINES_SHOWN = 3


@dataclass(frozen=True)
class Line:
    """One thing that happened, or how many when the same agent did several on the same goal."""

    kind: str
    goal_id: UUID
    actor: str
    subject: str
    link: str
    count: int = 1


@dataclass(frozen=True)
class Waiting:
    """What agents asked for. One line is enough, because the requests themselves are right below."""

    actors: list[str]
    question: str
    link: str
    count: int


@dataclass(frozen=True)
class Recap:
    lines: list[Line]
    hidden: int
    waiting: Waiting | None


def build(session: Session, names: Mapping[UUID, str], *, now: datetime) -> Recap | None:
    absence = visits.recap(session, now=now)
    if absence is None:
        return None
    lines = _together([_line(session, event, names) for event in absence.events])
    waiting = None
    if asked := absence.waiting:
        waiting = Waiting(
            actors=list(dict.fromkeys(names[each.requested_by] for each in asked)),
            question=asked[0].question,
            link=f"/#request-{asked[0].id}" if len(asked) == 1 else "/#requests",
            count=len(asked),
        )
    return Recap(lines[:LINES_SHOWN], sum(line.count for line in lines[LINES_SHOWN:]), waiting)


def _line(session: Session, event: Event, names: Mapping[UUID, str]) -> Line:
    tasks = f"/goals/{event.goal_id}/tasks"
    if event.type == EventType.TASK_DONE and event.actor_id:
        link = f"{tasks}#result-{event.payload['task_id']}"
        return Line("finished", event.goal_id, names[event.actor_id], event.payload["title"], link)
    decision = session.get_one(Decision, UUID(event.payload["decision_id"]))
    subject = event.payload.get("picked") or decision.summary
    return Line("decided", event.goal_id, names[decision.proposed_by], subject, f"{tasks}#decision-{decision.id}")


def _together(lines: list[Line]) -> list[Line]:
    groups: dict[tuple[str, UUID, str], list[Line]] = {}
    for line in lines:
        groups.setdefault((line.kind, line.goal_id, line.actor), []).append(line)
    sections = {"finished": "tasks", "decided": "decisions"}
    return [
        group[0]
        if len(group) == 1
        else Line(kind, goal_id, actor, "", f"/goals/{goal_id}/tasks#{sections[kind]}", len(group))
        for (kind, goal_id, actor), group in groups.items()
    ]
