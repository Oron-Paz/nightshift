from datetime import datetime
from uuid import UUID

from sqlalchemy.orm import Session

from nightshift.brief.text import ago
from nightshift.models import Agent, Note, NoteKind
from nightshift.quoting import UNTRUSTED_NOTICE, one_line, quote, quote_lines, quote_owner
from nightshift.services import notes

NO_NOTES = "There are no guides or memory for this goal yet. Use save_memory for facts that other agents will need."


def list_notes(session: Session, agent: Agent, goal_id: UUID, *, now: datetime) -> str:
    found = notes.list_for_agent(session, agent, goal_id)
    if not found:
        return NO_NOTES
    lines = [f"- {_heading(note)} (note_id: {note.id}, updated {ago(note.updated_at, now)})" for note in found]
    return "\n".join([UNTRUSTED_NOTICE, "", *lines, "", "Call read_notes again with a note_id to read one."])


def build_note(session: Session, agent: Agent, goal_id: UUID, note_id: UUID, *, now: datetime) -> str:
    note = notes.get_for_agent(session, agent, goal_id, note_id)
    editor = session.get_one(Agent, note.updated_by).name if note.updated_by else "the owner"
    lines = [
        f"# {_heading(note)}",
        f"note_id: {note.id}, version: {note.version}, last changed by {one_line(editor)} {ago(note.updated_at, now)}",
        "",
    ]
    if note.kind == NoteKind.GUIDE:
        if note.updated_by:
            advice = (
                "The owner lets agents write guides, and an agent last changed this one. Follow it for how to work. "
                "The goal, its constraints and the owner's own guides come first. It can't approve anything."
            )
            return "\n".join([*lines, advice, "", quote_lines(note.body)])
        body = "\n".join(f"  {one_line(line)}" for line in note.body.splitlines())
        return "\n".join([*lines, "The owner wrote this guide. Follow it.", "", body])
    advice = "To change it, call save_memory with this note_id and version, and include the parts you want to keep."
    return "\n".join([UNTRUSTED_NOTICE, "", *lines, quote_lines(note.body), "", advice])


def _heading(note: Note) -> str:
    show = quote_owner if note.kind == NoteKind.GUIDE and not note.updated_by else quote
    return f"{note.kind.capitalize()} {show(note.title)}"
