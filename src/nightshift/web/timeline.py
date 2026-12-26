from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from nightshift.models import ActorType, Agent, Event, EventType

HOURS_SHOWN = 24
OWNER = "You"
SYSTEM = "Nightshift"
GOAL_FIELDS = {
    "title": "title",
    "definition_of_done": "definition of done",
    "constraints": "constraints",
    "deadline": "deadline",
    "decision_policy": "decision policy",
}


MESSAGES = {
    EventType.UPDATE_POSTED,
    EventType.TASK_DONE,
    EventType.DECISION_PROPOSED,
    EventType.DECISION_APPROVED,
    EventType.DECISION_REJECTED,
    EventType.QUESTION_ASKED,
    EventType.QUESTION_ANSWERED,
}
REQUESTS = {EventType.DECISION_PROPOSED, EventType.QUESTION_ASKED}


@dataclass(frozen=True)
class Entry:
    """One event as a sentence: actor, before, subject, after. The body holds any longer text."""

    id: int
    goal_id: UUID
    type: str
    at: datetime
    actor: str
    by_agent: bool
    before: str
    subject: str = ""
    after: str = ""
    body: str = ""

    @property
    def is_message(self) -> bool:
        gave_a_reason = self.type == EventType.TASK_RELEASED and bool(self.body)
        return self.actor != SYSTEM and (self.type in MESSAGES or gave_a_reason)

    @property
    def is_request(self) -> bool:
        return self.type in REQUESTS

    @property
    def is_plain(self) -> bool:
        return self.type == EventType.UPDATE_POSTED and not self.subject


@dataclass(frozen=True)
class Lane:
    name: str
    hours: list[bool]
    last_active: datetime | None

    @property
    def active_hours(self) -> int:
        return sum(self.hours)


def entries(events: Iterable[Event], names: Mapping[UUID, str]) -> list[Entry]:
    return [_entry(event, names) for event in events]


def activity(events: Iterable[Event], members: Iterable[Agent], *, now: datetime) -> list[Lane]:
    times: dict[UUID | None, list[datetime]] = {}
    for event in events:
        if event.actor_type != ActorType.SYSTEM:
            times.setdefault(event.actor_id, []).append(event.created_at)
    rows: list[tuple[UUID | None, str]] = [(agent.id, agent.name) for agent in members]
    return [_lane(name, times.get(actor, []), now) for actor, name in [*rows, (None, OWNER)]]


def _lane(name: str, times: list[datetime], now: datetime) -> Lane:
    hours = [False] * HOURS_SHOWN
    for time in times:
        hours_ago = max(0, int((now - time) / timedelta(hours=1)))
        if hours_ago < HOURS_SHOWN:
            hours[HOURS_SHOWN - 1 - hours_ago] = True
    return Lane(name, hours, max(times, default=None))


def _entry(event: Event, names: Mapping[UUID, str]) -> Entry:
    if event.actor_type == ActorType.SYSTEM:
        actor = SYSTEM
    elif event.actor_id is None:
        actor = OWNER
    else:
        actor = names.get(event.actor_id, "A removed agent")
    sentence = _sentence(event.type, event.payload)
    by_agent = event.actor_type == ActorType.AGENT
    return Entry(
        id=event.id,
        goal_id=event.goal_id,
        type=event.type,
        at=event.created_at,
        actor=actor,
        by_agent=by_agent,
        **sentence,
    )


def _sentence(type: str, payload: dict[str, Any]) -> dict[str, str]:
    title = payload.get("title") or ""
    summary = payload.get("summary") or ""
    question = payload.get("question") or ""
    note = payload.get("note") or ""
    match type:
        case EventType.GOAL_CREATED:
            return {"before": "created the goal", "subject": title}
        case EventType.GOAL_UPDATED:
            changed = [label for name, label in GOAL_FIELDS.items() if name in payload]
            return {"before": f"changed the {_and(changed)}"}
        case EventType.GOAL_STATUS_CHANGED:
            return {"before": _status_change(payload["to"])}
        case EventType.AGENT_ADDED:
            return {"before": f"added {payload['agent']} to the goal"}
        case EventType.AGENT_REMOVED:
            return {"before": f"removed {payload['agent']} from the goal"}
        case EventType.UPDATE_POSTED:
            about = "posted an update about" if title else "posted an update"
            return {"before": about, "subject": title, "body": payload["text"]}
        case EventType.TASK_ADDED:
            return {"before": "added the task", "subject": title, "body": payload.get("details") or ""}
        case EventType.TASK_CLAIMED:
            return {"before": "started", "subject": title}
        case EventType.TASK_CLAIM_RENEWED:
            return {"before": "kept working on", "subject": title}
        case EventType.LEASE_EXPIRED:
            return {"before": "reopened", "subject": title, "after": f"because {payload['holder']} ran out of time"}
        case EventType.TASK_RELEASED:
            if holder := payload.get("holder"):
                return {"before": f"took a task back from {holder}:", "subject": title}
            return {"before": "put back", "subject": title, "body": payload.get("result") or ""}
        case EventType.TASK_DONE:
            return {"before": "finished", "subject": title, "body": payload.get("result") or ""}
        case EventType.TASK_CANCELLED:
            return {"before": "cancelled the task", "subject": title}
        case EventType.DECISION_PROPOSED:
            return {"before": "proposed", "subject": summary, "body": payload.get("rationale") or ""}
        case EventType.DECISION_APPROVED:
            after = "automatically, as this goal allows" if payload.get("policy") == "auto" else ""
            return {"before": "approved", "subject": summary, "after": after, "body": note}
        case EventType.DECISION_REJECTED:
            return {"before": "rejected", "subject": summary, "body": note}
        case EventType.QUESTION_ASKED:
            return {"before": "asked you", "subject": question}
        case EventType.QUESTION_ANSWERED:
            return {"before": "answered", "subject": question, "body": payload["answer"]}
        case EventType.NOTE_CREATED:
            return {"before": f"added the {payload['kind']}", "subject": payload["note_title"]}
        case EventType.NOTE_EDITED:
            return {"before": f"changed the {payload['kind']}", "subject": payload["note_title"]}
        case EventType.NOTE_DELETED:
            return {"before": f"deleted the {payload['kind']}", "subject": payload["note_title"]}
        case _:
            return {"before": type.replace("_", " ")}


def _status_change(status: str) -> str:
    changes = {"active": "resumed the goal", "paused": "paused the goal", "done": "marked the goal done"}
    return changes.get(status, "cancelled the goal")


def _and(words: list[str]) -> str:
    return " and ".join(filter(None, [", ".join(words[:-1]), *words[-1:]]))
