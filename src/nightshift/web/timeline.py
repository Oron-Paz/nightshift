import re
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from nightshift import links
from nightshift.models import ActorType, Event, EventType
from nightshift.services import mentions

CONTINUES_WITHIN = timedelta(minutes=10)
SHORTEST_RUN = 4
OWNER = "You"
SYSTEM = "NightShift"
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
VERDICTS = {EventType.DECISION_APPROVED, EventType.DECISION_REJECTED, EventType.QUESTION_ANSWERED}
QUESTIONS = {EventType.QUESTION_ASKED, EventType.QUESTION_ANSWERED}
HEADING = re.compile(r"\s*(?:#{1,6}\s+(.+?)\s*#*|\*\*([^*]+)\*\*:?)\s*")
BOLD = re.compile(r"\*\*(\S(?:[^*\n]*\S)?)\*\*")
NAMED_LINK = re.compile(r"\[([^\]\n]+)\]\((https?://[^\s()]+)\)")
LONGEST_HEADING = 80
FEWEST_SHOUTED = 5
LIST_ITEM = re.compile(r"\s*(?:(\d{1,3})[.)]|[-*•])\s+(\S.*)")


@dataclass
class Block:
    """A heading, a paragraph, or a list whose items keep the numbers their author gave them."""

    kind: str
    text: str = ""
    items: list[tuple[str, str]] = field(default_factory=list)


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
    request: str = ""
    choices: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])
    to: list[str] = field(default_factory=list[str])
    disagrees: bool = False
    continues: bool = False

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

    @property
    def is_update(self) -> bool:
        return self.type == EventType.UPDATE_POSTED

    @property
    def is_result(self) -> bool:
        return self.type == EventType.TASK_DONE

    @property
    def is_verdict(self) -> bool:
        return self.type in VERDICTS

    @property
    def is_reply(self) -> bool:
        return self.is_update and bool(self.request)

    @property
    def is_question(self) -> bool:
        return self.type in QUESTIONS or self.is_reply

    @property
    def asks(self) -> bool:
        return self.type == EventType.QUESTION_ASKED

    @property
    def is_minor(self) -> bool:
        return not self.is_message and self.type != EventType.GOAL_STATUS_CHANGED

    @property
    def linking_text(self) -> str:
        return f"{self.subject}\n{self.body}" if self.is_request else self.body


@dataclass(frozen=True)
class Run:
    """Minor events in a row, shown folded."""

    entries: list[Entry]

    @property
    def actors(self) -> list[Entry]:
        return list({entry.actor: entry for entry in self.entries}.values())


def entries(events: Iterable[Event], names: Mapping[UUID, str]) -> list[Entry]:
    return [_entry(event, names) for event in events]


def grouped(entries: Iterable[Entry]) -> list[Entry]:
    shown: list[Entry] = []
    for entry in entries:
        shown.append(replace(entry, continues=bool(shown) and _continues(shown[-1], entry)))
    return shown


def _continues(last: Entry, entry: Entry) -> bool:
    return (
        last.is_message
        and entry.is_message
        and (last.actor, last.by_agent, last.goal_id) == (entry.actor, entry.by_agent, entry.goal_id)
        and entry.at - last.at < CONTINUES_WITHIN
    )


def folded(entries: Iterable[Entry]) -> list[Entry | Run]:
    rows: list[Entry | Run] = []
    run: list[Entry] = []
    for entry in entries:
        if run and not (entry.is_minor and _same_day_and_goal(run[-1], entry)):
            rows += _fold(run)
            run = []
        if entry.is_minor:
            run.append(entry)
        else:
            rows.append(entry)
    return rows + _fold(run)


def _same_day_and_goal(last: Entry, entry: Entry) -> bool:
    days = [each.at.astimezone(UTC).date() for each in (last, entry)]
    return days[0] == days[1] and last.goal_id == entry.goal_id


def _fold(run: list[Entry]) -> list[Entry | Run]:
    if len(run) < SHORTEST_RUN:
        return list(run)
    return [Run(run[:-1]), run[-1]]


def blocks(text: str, carded: Collection[str] = ()) -> list[Block]:
    """The parts of a message. A line that is only an address with a card below is left out."""
    found: list[Block] = []
    for line in NAMED_LINK.sub(r"\1 \2", text).splitlines():
        if (link := links.parse(line.strip())) and link.url in carded:
            continue
        if heading := _heading(line):
            found += [Block("heading", heading), Block("text")]
            continue
        item = LIST_ITEM.fullmatch(line)
        last = found[-1] if found else None
        if item:
            kind = "ordered" if item[1] else "bulleted"
            if last is None or last.kind != kind:
                last = Block(kind)
                found.append(last)
            last.items.append((item[1] or "", item[2]))
        elif last and last.items and line.startswith((" ", "\t")) and line.strip():
            number, words = last.items[-1]
            last.items[-1] = (number, f"{words}\n{line.strip()}")
        elif last and last.kind == "text":
            last.text += f"\n{line}"
        else:
            found.append(Block("text", line))
    for block in found:
        block.text = block.text.strip("\n")
    return [block for block in found if block.items or block.text.strip()]


def _heading(line: str) -> str:
    if marked := HEADING.fullmatch(line):
        return marked[1] or marked[2]
    shouted = line.isupper() and len(line.split()) > 1 and sum(map(str.isalpha, line)) >= FEWEST_SHOUTED
    return line.strip() if shouted and len(line) <= LONGEST_HEADING else ""


def emphasis(text: str) -> list[tuple[str, bool]]:
    """Text split into pieces that say whether they're bold."""
    return [(piece, number % 2 == 1) for number, piece in enumerate(BOLD.split(text)) if piece]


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
        request=event.payload.get("decision_id") or event.payload.get("approval_id") or "",
        choices=event.payload.get("choices") or [],
        to=[names.get(agent_id, "a removed agent") for agent_id in mentions.addressed(event)],
        disagrees="disagrees" in event.payload,
        continues=False,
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
            if picked := payload.get("picked"):
                return {"before": "picked", "subject": picked, "after": after}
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
