from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from nightshift import limits
from nightshift.models import ActorType, Approval, ApprovalStatus, Event, EventType, OwnerVisit

ONLY_ROW = 1


@dataclass(frozen=True)
class Absence:
    left_at: datetime
    waiting: list[Approval]
    events: list[Event]


def record(session: Session, *, now: datetime) -> None:
    """The owner did something here. A long enough gap since the last time becomes the absence to recap."""
    session.execute(insert(OwnerVisit).values(id=ONLY_ROW, last_seen_at=now).on_conflict_do_nothing())
    visit = _locked(session)
    if visit is None:
        return
    if now - visit.last_seen_at >= limits.AWAY_AFTER:
        visit.left_at, visit.returned_at, visit.recap_until = visit.last_seen_at, now, None
    visit.last_seen_at = max(visit.last_seen_at, now)


def recap(session: Session, *, now: datetime) -> Absence | None:
    """What happened during the last absence. Reading it starts the short time that it stays on Home."""
    visit = _locked(session)
    if visit is None or visit.left_at is None or visit.returned_at is None:
        return None
    if visit.recap_until and now >= visit.recap_until:
        return None
    absence = Absence(
        left_at=visit.left_at,
        waiting=list(
            session.scalars(
                select(Approval)
                .where(
                    Approval.status == ApprovalStatus.PENDING,
                    Approval.created_at > visit.left_at,
                    Approval.created_at <= visit.returned_at,
                )
                .order_by(Approval.created_at, Approval.id)
            )
        ),
        events=list(
            session.scalars(
                select(Event)
                .where(
                    Event.type.in_([EventType.TASK_DONE, EventType.DECISION_APPROVED]),
                    Event.actor_type != ActorType.OWNER,
                    Event.created_at > visit.left_at,
                    Event.created_at <= visit.returned_at,
                )
                .order_by(Event.id.desc())
            )
        ),
    )
    if not (absence.waiting or absence.events):
        return None
    visit.recap_until = visit.recap_until or now + limits.RECAP_SHOWN_FOR
    return absence


def dismiss_recap(session: Session) -> None:
    if visit := _locked(session):
        visit.left_at = visit.returned_at = visit.recap_until = None


def _locked(session: Session) -> OwnerVisit | None:
    return session.get(OwnerVisit, ONLY_ROW, with_for_update=True)
