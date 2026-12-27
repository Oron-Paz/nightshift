from sqlalchemy import func, select
from sqlalchemy.orm import Session

from nightshift import limits
from nightshift.models import Event, EventType

MESSAGES = (
    EventType.UPDATE_POSTED,
    EventType.TASK_DONE,
    EventType.TASK_RELEASED,
    EventType.DECISION_PROPOSED,
    EventType.DECISION_APPROVED,
    EventType.DECISION_REJECTED,
    EventType.QUESTION_ASKED,
    EventType.QUESTION_ANSWERED,
)
FIELDS = ("title", "text", "result", "summary", "rationale", "question", "answer", "note", "picked")


def messages(session: Session, wanted: str) -> list[Event]:
    """The newest messages that contain every word, on any goal."""
    words = wanted.encode(errors="replace").decode().split()
    if not words:
        return []
    said = func.concat_ws(" ", *(Event.payload[field].astext for field in FIELDS))
    matches = [said.icontains(word, autoescape=True) for word in words]
    query = select(Event).where(Event.type.in_(MESSAGES), *matches).order_by(Event.id.desc())
    return list(session.scalars(query.limit(limits.SEARCH_RESULTS)))
