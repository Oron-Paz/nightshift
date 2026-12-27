from datetime import datetime
from uuid import UUID

from sqlalchemy import Select, or_, select
from sqlalchemy.orm import Session

from nightshift import limits
from nightshift.errors import Conflict, Invalid, NotFound
from nightshift.models import Agent, EventType, Note, NoteKind, NoteRevision
from nightshift.services import access, events, preferences, validation

NOTE_NOT_FOUND = "No such note. Call read_notes with only a goal_id to list the notes you can read."


def list_all(session: Session) -> list[Note]:
    return list(session.scalars(_current().order_by(Note.goal_id.is_not(None), Note.kind, Note.title, Note.id)))


def list_for_goal(session: Session, goal_id: UUID) -> list[Note]:
    in_reach = or_(Note.goal_id == goal_id, Note.goal_id.is_(None))
    return list(
        session.scalars(_current().where(in_reach).order_by(Note.kind, Note.goal_id.is_(None), Note.title, Note.id))
    )


def list_for_agent(session: Session, agent: Agent, goal_id: UUID) -> list[Note]:
    access.membership(session, agent, goal_id)
    return list_for_goal(session, goal_id)


def get(session: Session, note_id: UUID) -> Note:
    note = session.scalar(_current().where(Note.id == note_id))
    if note is None:
        raise NotFound(NOTE_NOT_FOUND)
    return note


def get_for_agent(session: Session, agent: Agent, goal_id: UUID, note_id: UUID) -> Note:
    access.membership(session, agent, goal_id)
    note = get(session, note_id)
    if note.goal_id not in (None, goal_id):
        raise NotFound(NOTE_NOT_FOUND)
    return note


def revisions(session: Session, note_id: UUID, *, before: int | None = None, limit: int = 50) -> list[NoteRevision]:
    query = select(NoteRevision).where(NoteRevision.note_id == note_id)
    if before is not None:
        query = query.where(NoteRevision.version < before)
    return list(session.scalars(query.order_by(NoteRevision.version.desc()).limit(limit)))


def revision(session: Session, note_id: UUID, version: int) -> NoteRevision:
    found = session.get(NoteRevision, (note_id, version))
    if found is None:
        raise NotFound("No such version.")
    return found


def create(session: Session, kind: NoteKind, title: str, body: str, *, goal_id: UUID | None, now: datetime) -> Note:
    if kind == NoteKind.MEMORY and goal_id is None:
        raise Invalid("Memory belongs to a goal. Choose one, or write a guide instead.")
    if goal_id:
        access.lock_goal(session, goal_id)
    return _create(session, kind, title, body, goal_id=goal_id, agent=None, now=now)


def edit(session: Session, note_id: UUID, title: str, body: str, *, version: int, now: datetime) -> Note:
    note = _lock(session, note_id)
    return _edit(session, note, title, body, version=version, agent=None, now=now)


def delete(session: Session, note_id: UUID, *, now: datetime) -> Note:
    note = _lock(session, note_id)
    note.deleted_at = now
    _record(session, note, EventType.NOTE_DELETED, agent=None, now=now)
    return note


def remember(
    session: Session,
    agent: Agent,
    goal_id: UUID,
    title: str,
    body: str,
    *,
    kind: NoteKind = NoteKind.MEMORY,
    note_id: UUID | None = None,
    version: int | None = None,
    now: datetime,
) -> Note:
    access.lock_for_agent_write(session, agent, goal_id)
    if note_id is None:
        if kind == NoteKind.GUIDE:
            _check_may_write_guides(session)
        return _create(session, kind, title, body, goal_id=goal_id, agent=agent, now=now)
    note = session.get(Note, note_id, populate_existing=True)
    if note is None or note.deleted_at or note.goal_id not in (None, goal_id):
        raise NotFound(NOTE_NOT_FOUND)
    if note.kind == NoteKind.GUIDE:
        _check_may_write_guides(session)
        if note.goal_id is None:
            raise Conflict("That guide reaches every goal, so only the owner can change it. Use ask_owner instead.")
    if version is None:
        raise Invalid("Include the version you read, so you don't overwrite someone else's change.")
    return _edit(session, note, title, body, version=version, agent=agent, now=now)


def _check_may_write_guides(session: Session) -> None:
    if not preferences.get(session).agents_write_guides:
        raise Conflict("Only the owner can write guides here. Save it as memory, or use ask_owner to suggest it.")


def _create(
    session: Session,
    kind: NoteKind,
    title: str,
    body: str,
    *,
    goal_id: UUID | None,
    agent: Agent | None,
    now: datetime,
) -> Note:
    title, body = _checked(title, body)
    if len(_siblings(session, kind, goal_id)) >= limits.NOTES_PER_SHELF:
        raise Conflict(f"There are already {limits.NOTES_PER_SHELF} here. Update or combine existing ones instead.")
    note = Note(kind=kind, goal_id=goal_id, title=title, body=body, version=1, created_at=now, updated_at=now)
    note.updated_by = agent.id if agent else None
    session.add(note)
    session.flush()
    _keep_revision(session, note)
    _record(session, note, EventType.NOTE_CREATED, agent=agent, now=now)
    return note


def _edit(
    session: Session, note: Note, title: str, body: str, *, version: int, agent: Agent | None, now: datetime
) -> Note:
    title, body = _checked(title, body)
    if version != note.version:
        raise Conflict(
            f"This note changed since you read it. It's now version {note.version}. Read it again, then "
            "combine your change with it."
        )
    if (title, body) == (note.title, note.body):
        return note
    note.title, note.body = title, body
    note.version += 1
    note.updated_by = agent.id if agent else None
    note.updated_at = now
    _keep_revision(session, note)
    _record(session, note, EventType.NOTE_EDITED, agent=agent, now=now)
    return note


def _checked(title: str, body: str) -> tuple[str, str]:
    title = " ".join(validation.text(title, "Title", limits.NOTE_TITLE).split())
    return title, validation.text(body, "Text", limits.NOTE_BODY)


def _lock(session: Session, note_id: UUID) -> Note:
    note = get(session, note_id)
    if note.goal_id:
        access.lock_goal(session, note.goal_id)
    locked = session.scalar(
        _current().where(Note.id == note_id).with_for_update().execution_options(populate_existing=True)
    )
    if locked is None:
        raise NotFound(NOTE_NOT_FOUND)
    return locked


def _siblings(session: Session, kind: NoteKind, goal_id: UUID | None) -> list[UUID]:
    same_goal = Note.goal_id == goal_id if goal_id else Note.goal_id.is_(None)
    return list(session.scalars(select(Note.id).where(Note.kind == kind, same_goal, Note.deleted_at.is_(None))))


def _current() -> Select[Note]:
    return select(Note).where(Note.deleted_at.is_(None))


def _keep_revision(session: Session, note: Note) -> None:
    session.add(
        NoteRevision(
            note_id=note.id,
            version=note.version,
            title=note.title,
            body=note.body,
            saved_by=note.updated_by,
            saved_at=note.updated_at,
        )
    )
    session.flush()


def _record(session: Session, note: Note, type: EventType, *, agent: Agent | None, now: datetime) -> None:
    if note.goal_id:
        payload = {"note_id": str(note.id), "kind": note.kind, "note_title": note.title, "version": note.version}
        events.record(session, note.goal_id, type, payload, now=now, agent=agent)
