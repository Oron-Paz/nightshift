from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from nightshift.models import (
    ActorType,
    Agent,
    Approval,
    ApprovalStatus,
    Decision,
    DecisionStatus,
    Event,
    EventType,
    Goal,
    Note,
    Task,
    TaskStatus,
)
from nightshift.services import approvals, notes, tasks

MAX_LISTED = 30
ROUTINE = {
    EventType.TASK_ADDED: ("task added", "tasks added"),
    EventType.TASK_CLAIMED: ("task claimed", "tasks claimed"),
    EventType.LEASE_EXPIRED: ("claim expired", "claims expired"),
    EventType.DECISION_PROPOSED: ("decision proposed", "decisions proposed"),
    EventType.QUESTION_ASKED: ("question asked", "questions asked"),
}
HIDDEN = (EventType.GOAL_CREATED, EventType.AGENT_ADDED, EventType.AGENT_REMOVED, EventType.TASK_CLAIM_RENEWED)


@dataclass(frozen=True)
class Changes:
    news: list[Event]
    news_count: int
    routine: dict[str, int]


@dataclass(frozen=True)
class Tasks:
    mine: list[Task]
    others: list[Task]
    claimable: list[Task]
    notes: dict[UUID, Event]
    finished: list[Event]
    finished_count: int
    total: int
    last_added: datetime | None


@dataclass(frozen=True)
class Requests:
    approved: list[tuple[Decision, Approval | None]]
    pending: list[Approval]
    answered: list[Approval]
    answered_count: int
    proposals: dict[UUID, Decision]
    last_proposed: datetime | None


@dataclass(frozen=True)
class State:
    agent: Agent
    goal: Goal
    now: datetime
    last_event_seen: int
    names: dict[UUID, str]
    owner_tasks: set[str]
    changes: Changes
    tasks: Tasks
    requests: Requests
    notes: list[Note]

    def name(self, agent_id: UUID | None) -> str:
        if agent_id is None:
            return "the owner"
        return "you" if agent_id == self.agent.id else self.names[agent_id]


def load(session: Session, agent: Agent, goal: Goal, last_event_seen: int, *, now: datetime) -> State:
    changes = _changes(session, agent, goal.id, last_event_seen)
    goal_tasks = _tasks(session, agent, goal.id, now=now)
    return State(
        agent=agent,
        goal=goal,
        now=now,
        last_event_seen=last_event_seen,
        names={agent_id: name for agent_id, name in session.execute(select(Agent.id, Agent.name))},
        owner_tasks=_owner_tasks(session, [*changes.news, *goal_tasks.finished]),
        changes=changes,
        tasks=goal_tasks,
        requests=_requests(session, goal.id),
        notes=notes.list_for_goal(session, goal.id),
    )


def gave_up(note: Event | None, agent: Agent) -> bool:
    return note is not None and note.type == EventType.TASK_RELEASED and note.actor_id == agent.id


def _changes(session: Session, agent: Agent, goal_id: UUID, last_event_seen: int) -> Changes:
    lost_claim = and_(Event.type == EventType.LEASE_EXPIRED, Event.payload["holder"].astext == agent.name)
    is_news = or_(
        and_(Event.type.not_in([*ROUTINE, *HIDDEN]), Event.actor_type != ActorType.SYSTEM),
        lost_claim,
    )
    unseen = (Event.goal_id == goal_id, Event.id > last_event_seen, Event.actor_id.is_distinct_from(agent.id))
    news = session.scalars(select(Event).where(*unseen, is_news).order_by(Event.id.desc()).limit(MAX_LISTED))
    counts = session.execute(
        select(Event.type, func.count(), func.count().filter(is_news)).where(*unseen).group_by(Event.type)
    ).all()
    return Changes(
        news=list(news),
        news_count=sum(news_count for _, _, news_count in counts),
        routine={type: count - news_count for type, count, news_count in counts if count > news_count},
    )


def _tasks(session: Session, agent: Agent, goal_id: UUID, *, now: datetime) -> Tasks:
    live = list(
        session.scalars(
            select(Task)
            .where(Task.goal_id == goal_id, Task.status.in_([TaskStatus.OPEN, TaskStatus.CLAIMED]))
            .order_by(Task.created_at, Task.id)
        )
    )
    held = sorted(
        (task for task in live if tasks.is_held(task, now=now)),
        key=lambda task: (task.lease_expires_at, task.created_at, task.id),
    )
    mine = [task for task in held if task.claimed_by == agent.id]
    claimable = _owner_first([task for task in live if tasks.is_claimable(task, now=now)])
    task_notes = _latest_notes(session, goal_id, [*mine[:MAX_LISTED], *claimable[:MAX_LISTED]])
    best = min(claimable, key=lambda task: _reluctance(task, task_notes.get(task.id), agent), default=None)
    claimable.sort(key=lambda task: task is not best)
    counts = session.execute(
        select(Task.status, func.count(), func.max(Task.created_at))
        .where(Task.goal_id == goal_id)
        .group_by(Task.status)
    ).all()
    finished = session.scalars(
        select(Event)
        .where(Event.goal_id == goal_id, Event.type == EventType.TASK_DONE)
        .order_by(Event.id.desc())
        .limit(MAX_LISTED)
    )
    return Tasks(
        mine=mine,
        others=[task for task in held if task.claimed_by != agent.id],
        claimable=claimable,
        notes=task_notes,
        finished=list(finished),
        finished_count=sum(count for status, count, _ in counts if status == TaskStatus.DONE),
        total=sum(count for _, count, _ in counts),
        last_added=max((added for _, _, added in counts), default=None),
    )


def _owner_first(open_tasks: list[Task]) -> list[Task]:
    added: Counter[UUID | None] = Counter()
    ranks = {}
    for task in open_tasks:
        ranks[task.id] = (task.created_by is not None, added[task.created_by])
        added[task.created_by] += 1
    return sorted(open_tasks, key=lambda task: ranks[task.id])


def _reluctance(task: Task, note: Event | None, agent: Agent) -> int:
    if task.claimed_by == agent.id:
        return 0
    return 2 if gave_up(note, agent) else 1


def _latest_notes(session: Session, goal_id: UUID, about: list[Task]) -> dict[UUID, Event]:
    if not about:
        return {}
    task_id = Event.payload["task_id"].astext
    latest = (
        select(func.max(Event.id))
        .where(
            Event.goal_id == goal_id,
            Event.type.in_([EventType.UPDATE_POSTED, EventType.TASK_RELEASED]),
            Event.actor_id.is_not(None),
            task_id.in_([str(task.id) for task in about]),
        )
        .group_by(task_id)
    )
    return {
        UUID(event.payload["task_id"]): event for event in session.scalars(select(Event).where(Event.id.in_(latest)))
    }


def _owner_tasks(session: Session, events: Iterable[Event]) -> set[str]:
    task_ids = {UUID(event.payload["task_id"]) for event in events if "task_id" in event.payload}
    return {
        str(task_id)
        for task_id in session.scalars(select(Task.id).where(Task.id.in_(task_ids), Task.created_by.is_(None)))
    }


def _requests(session: Session, goal_id: UUID) -> Requests:
    approved = session.execute(
        select(Decision, Approval)
        .outerjoin(Approval, Approval.decision_id == Decision.id)
        .where(Decision.goal_id == goal_id, Decision.status == DecisionStatus.APPROVED)
        .order_by(Decision.resolved_at, Decision.created_at, Decision.id)
    )
    is_answered = (
        Approval.goal_id == goal_id,
        Approval.status.in_([ApprovalStatus.ANSWERED, ApprovalStatus.REJECTED]),
    )
    answered = session.scalars(
        select(Approval)
        .where(*is_answered)
        .order_by(Approval.resolved_at.desc(), Approval.created_at.desc(), Approval.id)
        .limit(MAX_LISTED)
    )
    return Requests(
        approved=[(decision, approval) for decision, approval in approved],
        pending=approvals.list_pending(session, goal_id),
        answered=list(answered),
        answered_count=session.scalar(select(func.count()).select_from(Approval).where(*is_answered)) or 0,
        proposals={decision.id: decision for decision in approvals.list_decisions(session, goal_id)},
        last_proposed=session.scalar(select(func.max(Decision.created_at)).where(Decision.goal_id == goal_id)),
    )
