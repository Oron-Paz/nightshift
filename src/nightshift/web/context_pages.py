import re
from dataclasses import dataclass
from pathlib import PurePath
from typing import Annotated, Any
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, File, Form, Request, Response, UploadFile
from fastapi.responses import PlainTextResponse
from sqlalchemy.orm import Session

from nightshift import limits
from nightshift.context import AppContext
from nightshift.errors import Invalid, NightshiftError, NotFound
from nightshift.models import Goal, GoalStatus, Note, NoteKind
from nightshift.services import agents, goals, notes
from nightshift.web import note_diff
from nightshift.web.forms import FormText, Rejected, redirect, rejected
from nightshift.web.templating import render_page

VERSIONS_SHOWN = 50
FILE_TYPES = (".md", ".txt")
DELETED_WHILE_EDITING = "This was deleted while you were editing. Your text is below, ready to save again."


@dataclass(frozen=True)
class Shelf:
    goal: Goal
    notes: list[Note]


def _names(session: Session) -> dict[UUID, str]:
    return {agent.id: agent.name for agent in agents.list_all(session)}


def _imported(file: UploadFile | None) -> tuple[str, str]:
    path = PurePath(file.filename or "") if file else PurePath()
    if file is None or not path.name:
        raise Invalid("Choose a file first.")
    if path.suffix.lower() not in FILE_TYPES:
        raise Invalid("Choose a .md or .txt file.")
    try:
        text = file.file.read().decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise Invalid("That file isn't plain text. Save it as UTF-8 text and try again.") from error
    return path.stem[: limits.NOTE_TITLE], text.replace("\r\n", "\n")


def _download_name(title: str) -> str:
    plain = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-") or "note"
    full = quote(re.sub(r'[/\\:*?"<>|]', "-", title), safe="")
    return f"attachment; filename=\"{plain}.md\"; filename*=UTF-8''{full}.md"


def add_routes(router: APIRouter, context: AppContext) -> None:
    def form_page(
        request: Request,
        session: Session,
        values: dict[str, Any],
        *,
        note: Note | None = None,
        problem: Rejected | None = None,
        changed: bool = False,
    ) -> Response:
        return render_page(
            request,
            session,
            "note_form.html",
            now=context.now(),
            status_code=problem.status_code if problem else 200,
            note=note,
            goals=goals.list_all(session),
            names=_names(session),
            values=values,
            changed=changed,
            rejected=problem,
        )

    def history_page(
        request: Request,
        session: Session,
        note_id: UUID,
        *,
        version: int | None = None,
        before: int | None = None,
        problem: Rejected | None = None,
    ) -> Response:
        note = notes.get(session, note_id)
        shown = notes.revision(session, note_id, note.version if version is None else version)
        previous = notes.revision(session, note_id, shown.version - 1) if shown.version > 1 else None
        listed = notes.revisions(session, note_id, before=before, limit=VERSIONS_SHOWN + 1)
        return render_page(
            request,
            session,
            "note_history.html",
            now=context.now(),
            status_code=problem.status_code if problem else 200,
            note=note,
            shown=shown,
            previous=previous,
            diff=note_diff.compare(previous.body, shown.body) if previous else [],
            revisions=listed[:VERSIONS_SHOWN],
            older=listed[VERSIONS_SHOWN - 1].version if len(listed) > VERSIONS_SHOWN else None,
            names=_names(session),
            rejected=problem,
        )

    @router.get("/context")
    def list_notes(request: Request) -> Response:
        with context.database.transaction() as session:
            everything = notes.list_all(session)
            shelves = [
                Shelf(goal, [note for note in everything if note.goal_id == goal.id])
                for goal in goals.list_all(session)
            ]
            open_statuses = (GoalStatus.ACTIVE, GoalStatus.PAUSED)
            return render_page(
                request,
                session,
                "context.html",
                now=context.now(),
                shared=[note for note in everything if note.goal_id is None],
                shelves=[shelf for shelf in shelves if shelf.notes or shelf.goal.status in open_statuses],
                names=_names(session),
            )

    @router.get("/context/new")
    def new_note(request: Request, kind: NoteKind = NoteKind.GUIDE, goal_id: UUID | None = None) -> Response:
        with context.database.transaction() as session:
            return form_page(request, session, {"kind": kind, "goal_id": goal_id, "title": "", "body": ""})

    @router.post("/context")
    def create_note(
        request: Request,
        title: FormText = "",
        body: FormText = "",
        kind: Annotated[NoteKind, Form()] = NoteKind.GUIDE,
        goal_id: Annotated[UUID | None, Form()] = None,
    ) -> Response:
        try:
            with context.database.transaction() as session:
                note = notes.create(session, kind, title, body, goal_id=goal_id, now=context.now())
        except NightshiftError as error:
            values = {"kind": kind, "goal_id": goal_id, "title": title, "body": body}
            with context.database.transaction() as session:
                return form_page(request, session, values, problem=rejected("note", error))
        return redirect(
            request,
            f"/context/{note.id}",
            f"{note.kind.capitalize()} saved. Agents can read it from their next check-in.",
        )

    @router.post("/context/import")
    def import_file(
        request: Request,
        title: FormText = "",
        body: FormText = "",
        kind: Annotated[NoteKind, Form()] = NoteKind.GUIDE,
        goal_id: Annotated[UUID | None, Form()] = None,
        file: Annotated[UploadFile | None, File()] = None,
    ) -> Response:
        values = {"kind": kind, "goal_id": goal_id, "title": title, "body": body}
        problem = None
        try:
            file_title, text = _imported(file)
            values |= {"title": title.strip() or file_title, "body": f"{body.rstrip()}\n\n{text}".strip()}
        except NightshiftError as error:
            problem = rejected("file", error)
        with context.database.transaction() as session:
            return form_page(request, session, values, problem=problem)

    @router.get("/context/{note_id:uuid}")
    def show_note(request: Request, note_id: UUID) -> Response:
        with context.database.transaction() as session:
            note = notes.get(session, note_id)
            goal = goals.get(session, note.goal_id) if note.goal_id else None
            return render_page(
                request, session, "note.html", now=context.now(), note=note, goal=goal, names=_names(session)
            )

    @router.get("/context/{note_id:uuid}/edit")
    def edit_note(request: Request, note_id: UUID) -> Response:
        with context.database.transaction() as session:
            note = notes.get(session, note_id)
            return form_page(request, session, {"title": note.title, "body": note.body}, note=note)

    @router.post("/context/{note_id:uuid}/edit")
    def save_note(
        request: Request,
        note_id: UUID,
        version: Annotated[int, Form()],
        title: FormText = "",
        body: FormText = "",
    ) -> Response:
        try:
            with context.database.transaction() as session:
                notes.edit(session, note_id, title, body, version=version, now=context.now())
        except NightshiftError as error:
            values = {"title": title, "body": body}
            with context.database.transaction() as session:
                note = session.get(Note, note_id)
                if note and note.deleted_at:
                    values |= {"kind": note.kind, "goal_id": note.goal_id}
                    problem = Rejected("note", DELETED_WHILE_EDITING, 409)
                    return form_page(request, session, values, problem=problem)
                note = notes.get(session, note_id)
                changed = note.version != version
                return form_page(request, session, values, note=note, problem=rejected("note", error), changed=changed)
        return redirect(request, f"/context/{note_id}", "Changes saved.")

    @router.post("/context/{note_id:uuid}/delete")
    def delete_note(request: Request, note_id: UUID) -> Response:
        with context.database.transaction() as session:
            kind = notes.get(session, note_id).kind
            notes.delete(session, note_id, now=context.now())
        return redirect(request, "/context", f"{kind.capitalize()} deleted.")

    @router.get("/context/{note_id:uuid}/history")
    def show_history(
        request: Request, note_id: UUID, version: int | None = None, before: int | None = None
    ) -> Response:
        with context.database.transaction() as session:
            return history_page(request, session, note_id, version=version, before=before)

    @router.post("/context/{note_id:uuid}/restore")
    def restore_version(
        request: Request, note_id: UUID, restore: Annotated[int, Form()], version: Annotated[int, Form()]
    ) -> Response:
        try:
            with context.database.transaction() as session:
                old = notes.revision(session, note_id, restore)
                notes.edit(session, note_id, old.title, old.body, version=version, now=context.now())
        except NotFound:
            raise
        except NightshiftError as error:
            with context.database.transaction() as session:
                return history_page(request, session, note_id, version=restore, problem=rejected("restore", error))
        return redirect(request, f"/context/{note_id}", f"Version {restore} restored as the newest version.")

    @router.get("/context/{note_id:uuid}/download")
    def download_note(note_id: UUID) -> Response:
        with context.database.transaction() as session:
            note = notes.get(session, note_id)
        headers = {"Content-Disposition": _download_name(note.title)}
        return PlainTextResponse(note.body, media_type="text/markdown", headers=headers)
