from datetime import datetime
from enum import StrEnum
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Identity, Index, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class GoalStatus(StrEnum):
    ACTIVE = "active"
    PAUSED = "paused"
    DONE = "done"
    CANCELLED = "cancelled"


class DecisionPolicy(StrEnum):
    OWNER = "owner"
    AUTO = "auto"


class TaskStatus(StrEnum):
    OPEN = "open"
    CLAIMED = "claimed"
    DONE = "done"
    CANCELLED = "cancelled"


class DecisionStatus(StrEnum):
    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"


class ApprovalStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    ANSWERED = "answered"


class NoteKind(StrEnum):
    GUIDE = "guide"
    MEMORY = "memory"


class WaitStatus(StrEnum):
    WORKING = "working"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


class ActorType(StrEnum):
    AGENT = "agent"
    OWNER = "owner"
    SYSTEM = "system"


class EventType(StrEnum):
    GOAL_CREATED = "goal_created"
    GOAL_UPDATED = "goal_updated"
    GOAL_STATUS_CHANGED = "goal_status_changed"
    AGENT_ADDED = "agent_added"
    AGENT_REMOVED = "agent_removed"
    UPDATE_POSTED = "update_posted"
    TASK_ADDED = "task_added"
    TASK_CLAIMED = "task_claimed"
    TASK_CLAIM_RENEWED = "task_claim_renewed"
    LEASE_EXPIRED = "lease_expired"
    TASK_RELEASED = "task_released"
    TASK_DONE = "task_done"
    TASK_CANCELLED = "task_cancelled"
    DECISION_PROPOSED = "decision_proposed"
    DECISION_APPROVED = "decision_approved"
    DECISION_REJECTED = "decision_rejected"
    QUESTION_ASKED = "question_asked"
    QUESTION_ANSWERED = "question_answered"
    NOTE_CREATED = "note_created"
    NOTE_EDITED = "note_edited"
    NOTE_DELETED = "note_deleted"


class Theme(StrEnum):
    SYSTEM = "system"
    LIGHT = "light"
    DARK = "dark"


def one_of(column: str, values: type[StrEnum]) -> CheckConstraint:
    allowed = ", ".join(f"'{value}'" for value in values)
    return CheckConstraint(f"{column} IN ({allowed})", name=column)


class Base(DeclarativeBase):
    type_annotation_map = {
        datetime: DateTime(timezone=True),
        str: Text,
        dict[str, Any]: JSONB,
        list[str]: JSONB,
        list[dict[str, Any]]: JSONB,
    }


Base.metadata.naming_convention = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Agent(Base):
    __tablename__ = "agents"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    name: Mapped[str] = mapped_column(unique=True)
    kind: Mapped[str]
    token_hash: Mapped[str] = mapped_column(unique=True)
    created_at: Mapped[datetime]
    last_seen_at: Mapped[datetime | None]
    revoked_at: Mapped[datetime | None]


class Wakeup(Base):
    __tablename__ = "wakeups"

    agent_id: Mapped[UUID] = mapped_column(ForeignKey("agents.id"), primary_key=True)
    url: Mapped[str]
    sealed_key: Mapped[str]
    created_at: Mapped[datetime]
    last_rung_at: Mapped[datetime | None]
    last_problem: Mapped[str | None]
    agent_wakes: Mapped[int] = mapped_column(default=0)
    agent_wakes_since: Mapped[datetime | None]


class Wait(Base):
    __tablename__ = "waits"
    __table_args__ = (one_of("status", WaitStatus),)

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    agent_id: Mapped[UUID] = mapped_column(ForeignKey("agents.id"), index=True)
    status: Mapped[str]
    created_at: Mapped[datetime]
    last_polled_at: Mapped[datetime]
    finished_at: Mapped[datetime | None]
    reply: Mapped[str]
    woken_by_agent: Mapped[bool] = mapped_column(default=False)
    held: Mapped[bool] = mapped_column(default=False)


class Invite(Base):
    __tablename__ = "invites"

    agent_id: Mapped[UUID] = mapped_column(ForeignKey("agents.id"), primary_key=True)
    code_hash: Mapped[str] = mapped_column(unique=True)
    expires_at: Mapped[datetime]
    used_at: Mapped[datetime | None]


class Goal(Base):
    __tablename__ = "goals"
    __table_args__ = (one_of("status", GoalStatus), one_of("decision_policy", DecisionPolicy))

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    title: Mapped[str]
    definition_of_done: Mapped[str]
    constraints: Mapped[str]
    deadline: Mapped[datetime | None]
    status: Mapped[str] = mapped_column(default=GoalStatus.ACTIVE)
    decision_policy: Mapped[str] = mapped_column(default=DecisionPolicy.OWNER)
    created_at: Mapped[datetime]


class GoalAgent(Base):
    __tablename__ = "goal_agents"

    goal_id: Mapped[UUID] = mapped_column(ForeignKey("goals.id"), primary_key=True)
    agent_id: Mapped[UUID] = mapped_column(ForeignKey("agents.id"), primary_key=True, index=True)
    last_event_seen: Mapped[int] = mapped_column(BigInteger, default=0)
    last_event_offered: Mapped[int] = mapped_column(BigInteger, default=0)


class Task(Base):
    __tablename__ = "tasks"
    __table_args__ = (
        one_of("status", TaskStatus),
        CheckConstraint(
            "(status = 'claimed') = (lease_expires_at IS NOT NULL) AND (status <> 'claimed' OR claimed_by IS NOT NULL)",
            name="lease",
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    goal_id: Mapped[UUID] = mapped_column(ForeignKey("goals.id"), index=True)
    title: Mapped[str]
    details: Mapped[str]
    status: Mapped[str] = mapped_column(default=TaskStatus.OPEN)
    claimed_by: Mapped[UUID | None] = mapped_column(ForeignKey("agents.id"))
    lease_expires_at: Mapped[datetime | None]
    result: Mapped[str | None]
    created_by: Mapped[UUID | None] = mapped_column(ForeignKey("agents.id"))
    created_at: Mapped[datetime]


class Activity(Base):
    """What an agent says it's doing right now. One row for each agent, replaced each time."""

    __tablename__ = "activities"

    agent_id: Mapped[UUID] = mapped_column(ForeignKey("agents.id"), primary_key=True)
    goal_id: Mapped[UUID] = mapped_column(ForeignKey("goals.id"))
    task_id: Mapped[UUID | None] = mapped_column(ForeignKey("tasks.id"))
    text: Mapped[str]
    page: Mapped[str | None]
    said_at: Mapped[datetime]


class Decision(Base):
    __tablename__ = "decisions"
    __table_args__ = (one_of("status", DecisionStatus),)

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    goal_id: Mapped[UUID] = mapped_column(ForeignKey("goals.id"), index=True)
    proposed_by: Mapped[UUID] = mapped_column(ForeignKey("agents.id"))
    summary: Mapped[str]
    rationale: Mapped[str]
    choices: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB(none_as_null=True))
    picked: Mapped[int | None]
    status: Mapped[str] = mapped_column(default=DecisionStatus.PROPOSED)
    created_at: Mapped[datetime]
    resolved_at: Mapped[datetime | None]

    @property
    def pick(self) -> dict[str, Any] | None:
        return self.choices[self.picked] if self.choices and self.picked is not None else None


class Approval(Base):
    __tablename__ = "approvals"
    __table_args__ = (one_of("status", ApprovalStatus),)

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    goal_id: Mapped[UUID] = mapped_column(ForeignKey("goals.id"), index=True)
    requested_by: Mapped[UUID] = mapped_column(ForeignKey("agents.id"))
    decision_id: Mapped[UUID | None] = mapped_column(ForeignKey("decisions.id"), unique=True)
    question: Mapped[str]
    options: Mapped[list[str] | None] = mapped_column(JSONB(none_as_null=True))
    status: Mapped[str] = mapped_column(default=ApprovalStatus.PENDING, index=True)
    answer: Mapped[str | None]
    created_at: Mapped[datetime]
    resolved_at: Mapped[datetime | None]


class Event(Base):
    __tablename__ = "events"
    __table_args__ = (one_of("actor_type", ActorType), Index("ix_events_goal_id_id", "goal_id", "id"))

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    goal_id: Mapped[UUID] = mapped_column(ForeignKey("goals.id"))
    actor_type: Mapped[str]
    actor_id: Mapped[UUID | None] = mapped_column(ForeignKey("agents.id"))
    type: Mapped[str]
    payload: Mapped[dict[str, Any]]
    created_at: Mapped[datetime]


class Note(Base):
    __tablename__ = "notes"
    __table_args__ = (
        one_of("kind", NoteKind),
        CheckConstraint("kind = 'guide' OR goal_id IS NOT NULL", name="memory_has_goal"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    goal_id: Mapped[UUID | None] = mapped_column(ForeignKey("goals.id"), index=True)
    kind: Mapped[str]
    title: Mapped[str]
    body: Mapped[str]
    version: Mapped[int]
    updated_by: Mapped[UUID | None] = mapped_column(ForeignKey("agents.id"))
    created_at: Mapped[datetime]
    updated_at: Mapped[datetime]
    deleted_at: Mapped[datetime | None]


class NoteRevision(Base):
    __tablename__ = "note_revisions"

    note_id: Mapped[UUID] = mapped_column(ForeignKey("notes.id"), primary_key=True)
    version: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str]
    body: Mapped[str]
    saved_by: Mapped[UUID | None] = mapped_column(ForeignKey("agents.id"))
    saved_at: Mapped[datetime]


class Preferences(Base):
    """The owner's settings, in a single row. The row is missing until they first save it."""

    __tablename__ = "preferences"
    __table_args__ = (
        CheckConstraint("id = 1", name="one_row"),
        one_of("theme", Theme),
        one_of("decision_policy", DecisionPolicy),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    theme: Mapped[str]
    check_in_hours: Mapped[int]
    decision_policy: Mapped[str]
    requests_per_agent: Mapped[int]
    tasks_per_agent: Mapped[int]
    agents_write_guides: Mapped[bool]
    agent_wakes_per_day: Mapped[int]
    show_link_previews: Mapped[bool]


class LinkPreview(Base):
    """What a linked page says about itself. The text and picture come from that site, and only the owner sees them."""

    __tablename__ = "link_previews"

    url: Mapped[str] = mapped_column(unique=True)
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    asked_at: Mapped[datetime]
    fetched_at: Mapped[datetime | None]
    title: Mapped[str]
    description: Mapped[str]
    price: Mapped[str]
    site: Mapped[str]
    landed_on: Mapped[str]
    picture: Mapped[bytes | None] = mapped_column(deferred=True)
    picture_type: Mapped[str | None]


class OwnerVisit(Base):
    """When the owner was last here, and the absence that Home should recap, in a single row."""

    __tablename__ = "owner_visit"
    __table_args__ = (CheckConstraint("id = 1", name="one_row"),)

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    last_seen_at: Mapped[datetime]
    left_at: Mapped[datetime | None]
    returned_at: Mapped[datetime | None]
    recap_until: Mapped[datetime | None]


class IdempotencyRecord(Base):
    __tablename__ = "idempotency_records"

    agent_id: Mapped[UUID] = mapped_column(ForeignKey("agents.id"), primary_key=True)
    key: Mapped[str] = mapped_column(primary_key=True)
    request_hash: Mapped[str]
    response: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(index=True)


class OAuthClient(Base):
    __tablename__ = "oauth_clients"

    client_id: Mapped[str] = mapped_column(primary_key=True)
    data: Mapped[dict[str, Any]]
    created_at: Mapped[datetime]


class OAuthGrant(Base):
    """A pending authorization, authorization code, access token or refresh token, keyed by the hash of its secret."""

    __tablename__ = "oauth_grants"

    secret_hash: Mapped[str] = mapped_column(primary_key=True)
    kind: Mapped[str]
    family_id: Mapped[UUID] = mapped_column(index=True)
    client_id: Mapped[str] = mapped_column(ForeignKey("oauth_clients.client_id"))
    agent_id: Mapped[UUID | None] = mapped_column(ForeignKey("agents.id"), index=True)
    data: Mapped[dict[str, Any]]
    expires_at: Mapped[datetime] = mapped_column(index=True)
    used_at: Mapped[datetime | None]
