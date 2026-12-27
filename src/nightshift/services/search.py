from sqlalchemy import and_, func, or_, select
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
CLOSE_ENOUGH = 0.5
SHORTEST_FUZZY = 4
FIELDS = ("title", "text", "result", "summary", "rationale", "question", "answer", "note", "picked")


def messages(session: Session, wanted: str) -> list[Event]:
    """The newest messages that contain every word or something spelled like it, exact ones first, on any goal."""
    words = wanted.encode(errors="replace").decode().split()
    if not words:
        return []
    said = func.concat_ws(" ", *(Event.payload[field].astext for field in FIELDS))
    exact = [said.icontains(word, autoescape=True) for word in words]
    close = [
        or_(match, func.word_similarity(word, said) >= CLOSE_ENOUGH) if len(word) >= SHORTEST_FUZZY else match
        for word, match in zip(words, exact, strict=True)
    ]
    query = select(Event).where(Event.type.in_(MESSAGES), *close).order_by(and_(*exact).desc(), Event.id.desc())
    return list(session.scalars(query.limit(limits.SEARCH_RESULTS)))
