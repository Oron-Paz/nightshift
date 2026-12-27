from dataclasses import dataclass
from typing import Any
from uuid import UUID

from nightshift import limits
from nightshift.brief.state import ROUTINE, State
from nightshift.brief.text import ago
from nightshift.clock import format_time
from nightshift.models import Approval, ApprovalStatus, Decision, Event, EventType, Note, NoteKind, Task
from nightshift.quoting import one_line, quote, quote_owner

FINDING_CHARS = 400
SNIPPET_CHARS = 200
POINTER_CHARS = 80


@dataclass(frozen=True)
class Lines:
    state: State
    detail: float

    def _limit(self, chars: int) -> int:
        return int(chars * self.detail)

    def approved(self, decision: Decision, approval: Approval | None) -> str:
        how = "" if approval else ", approved automatically"
        note = f". The owner said: {quote_owner(approval.answer)}" if approval and approval.answer else ""
        proposer = self._name(decision.proposed_by)
        return f"{quote(decision.summary)} (proposed by {proposer}{how}){self._pick(decision)}{note}"

    def _pick(self, decision: Decision) -> str:
        if decision.pick is None:
            return ""
        link = f" {quote(decision.pick['link'])}" if decision.pick["link"] and self.detail == 1 else ""
        return f". The pick: {_choice(decision.pick)}{link}"

    def _choices(self, request: Approval) -> list[dict[str, Any]]:
        decision = self.state.requests.proposals.get(request.decision_id) if request.decision_id else None
        return (decision.choices if decision else None) or []

    def finished(self, event: Event) -> str:
        is_new = event.id > self.state.last_event_seen and event.actor_id != self.state.agent.id
        result = quote(event.payload["result"], self._limit(FINDING_CHARS if is_new else SNIPPET_CHARS))
        task_id = event.payload["task_id"]
        return f"{self._event_title(event)} (task_id: {task_id}), by {self._name(event.actor_id)}: {result}"

    def mine(self, task: Task) -> str:
        return f"{self._task(task)}, lease ends {self._lease(task)}{self._details(task)}{self._progress(task)}"

    def open(self, task: Task) -> str:
        return f"{self._task(task)}{self._details(task)}{self._progress(task)}"

    def held(self, task: Task) -> str:
        return f"{self._name(task.claimed_by)}: {self._task_title(task)} until {self._lease(task)}"

    def pending(self, request: Approval) -> str:
        kind = "Decision proposed" if request.decision_id else "Question asked"
        shown = [*map(quote, request.options or []), *map(_choice, self._choices(request))]
        options = f" Options: {', '.join(shown)}" if shown else ""
        return f"{kind} by {self._name(request.requested_by)}: {quote(request.question)}{options}"

    def answered(self, request: Approval) -> str:
        asked = quote(request.question, self._limit(SNIPPET_CHARS))
        when = ago(request.resolved_at or request.created_at, self.state.now)
        if request.status == ApprovalStatus.REJECTED:
            outcome = f"proposed by {self._name(request.requested_by)}, was rejected {when}"
            if names := ", ".join(quote(choice["name"]) for choice in self._choices(request)):
                outcome += f". The owner wanted none of {names}"
        else:
            outcome = f"asked by {self._name(request.requested_by)}, was answered {when}"
        return f"{asked}, {outcome}. {self._reply(request)}"

    def _reply(self, request: Approval) -> str:
        if not request.answer:
            return "The owner gave no reason."
        if one_line(request.answer) in map(one_line, request.options or []):
            return f"The owner chose {quote(request.answer)}"
        return f"The owner said: {quote_owner(request.answer)}"

    def change(self, event: Event) -> str:
        return f"{ago(event.created_at, self.state.now)}, {self._change(event)}"

    def _change(self, event: Event) -> str:
        payload, who = event.payload, self._name(event.actor_id)
        match event.type:
            case EventType.UPDATE_POSTED:
                about = f" about {self._event_title(event)}" if "task_id" in payload else ""
                show = quote if event.actor_id else quote_owner
                how = "posted to disagree" if payload.get("disagrees") else "posted"
                if "reply_to" in payload:
                    how = f"answered {quote(payload['reply_to'], self._limit(POINTER_CHARS))}"
                said = show(payload["text"], self._limit(FINDING_CHARS))
                return f"{who} {how}{self._to(payload)}{about}: {said}"
            case EventType.TASK_DONE:
                return f"{who} finished {self._event_title(event)}"
            case EventType.TASK_RELEASED if "holder" in payload:
                holder = one_line(payload["holder"])
                return f"{self._event_title(event)} is open again because {holder} no longer has access"
            case EventType.TASK_RELEASED:
                note = f": {quote(payload['result'], self._limit(SNIPPET_CHARS))}" if payload.get("result") else ""
                return f"{who} gave up {self._event_title(event)}{note}"
            case EventType.LEASE_EXPIRED:
                return f"your claim on {self._event_title(event)} expired, so it went to another agent"
            case EventType.TASK_CANCELLED:
                return f"{who} cancelled {self._event_title(event)}"
            case EventType.DECISION_APPROVED:
                verdict = f"picked {quote(payload['picked'])} for" if "picked" in payload else "approved"
                return f"{who} {verdict} {quote(payload['summary'], self._limit(POINTER_CHARS))}"
            case EventType.DECISION_REJECTED:
                return f"{who} rejected {quote(payload['summary'], self._limit(POINTER_CHARS))}"
            case EventType.QUESTION_ANSWERED:
                return f"{who} answered {quote(payload['question'], self._limit(POINTER_CHARS))}"
            case EventType.NOTE_CREATED | EventType.NOTE_EDITED | EventType.NOTE_DELETED:
                verb = {EventType.NOTE_CREATED: "added", EventType.NOTE_EDITED: "changed"}.get(event.type, "deleted")
                by_owner = event.actor_id is None and event.type != EventType.NOTE_DELETED
                show = quote_owner if payload["kind"] == NoteKind.GUIDE and by_owner else quote
                return f"{who} {verb} the {payload['kind']} {show(payload['note_title'])}"
            case EventType.GOAL_UPDATED:
                return f"{who} changed the goal's {', '.join(sorted(payload)).replace('_', ' ')}"
            case EventType.GOAL_STATUS_CHANGED:
                return f"{who} changed the goal from {payload['from']} to {payload['to']}"
            case _:
                return f"{who}: {event.type.replace('_', ' ')}"

    def _to(self, payload: dict[str, Any]) -> str:
        addressed = [UUID(agent_id) for agent_id in payload.get("addressed_to", [])]
        if not addressed:
            return ""
        names = ["you" if agent_id == self.state.agent.id else self._name(agent_id) for agent_id in addressed]
        return f" to {', '.join(names)}"

    def note(self, note: Note) -> str:
        show = quote_owner if note.kind == NoteKind.GUIDE and not note.updated_by else quote
        when = ago(note.updated_at, self.state.now)
        return f"{note.kind.capitalize()} {show(note.title)} (note_id: {note.id}, updated {when})"

    def routine(self) -> str:
        counts = [
            f"{self.state.changes.routine[type]} {labels[self.state.changes.routine[type] > 1]}"
            for type, labels in ROUTINE.items()
            if type in self.state.changes.routine
        ]
        return f"Also: {', '.join(counts)}." if counts else ""

    def _progress(self, task: Task) -> str:
        parts = []
        if task.lease_expires_at and task.lease_expires_at <= self.state.now:
            whose = "Your" if task.claimed_by == self.state.agent.id else f"{self._name(task.claimed_by)}'s"
            parts.append(f"{whose} claim expired {ago(task.lease_expires_at, self.state.now)}.")
        if note := self.state.tasks.notes.get(task.id):
            verb = "Given up" if note.type == EventType.TASK_RELEASED else "Latest note"
            text = note.payload.get("text") or note.payload.get("result")
            said = f": {quote(text, self._limit(SNIPPET_CHARS))}" if text else ""
            parts.append(f"{verb} by {self._name(note.actor_id)} {ago(note.created_at, self.state.now)}{said}")
        return f"\n  {' '.join(parts)}" if parts else ""

    def _task(self, task: Task) -> str:
        return f"{self._task_title(task)} (task_id: {task.id}, added by {self._name(task.created_by)})"

    def _details(self, task: Task) -> str:
        show = quote if task.created_by else quote_owner
        return f": {show(task.details, self._limit(SNIPPET_CHARS))}" if task.details else ""

    def _task_title(self, task: Task) -> str:
        return self._title(task.title, by_owner=task.created_by is None)

    def _title(self, title: str, *, by_owner: bool) -> str:
        show = quote_owner if by_owner else quote
        return show(title, self._limit(limits.TITLE))

    def _event_title(self, event: Event) -> str:
        return self._title(event.payload["title"], by_owner=event.payload["task_id"] in self.state.owner_tasks)

    def _lease(self, task: Task) -> str:
        return format_time(task.lease_expires_at) if task.lease_expires_at else "unknown"

    def _name(self, agent_id: UUID | None) -> str:
        return one_line(self.state.name(agent_id))


def _choice(choice: dict[str, Any]) -> str:
    return quote(f"{choice['name']}, {choice['fact']}")
