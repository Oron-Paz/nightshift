from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from functools import partial
from uuid import UUID

from fastapi import APIRouter, Request, Response
from sqlalchemy.orm import Session

from nightshift.context import AppContext
from nightshift.errors import NightshiftError
from nightshift.models import Agent, Event, Goal, GoalStatus, Task
from nightshift.services import agents, approvals, events, goals, notes, tasks, updates
from nightshift.web import timeline
from nightshift.web.forms import FormText, Rejected, redirect, rejected
from nightshift.web.templating import render_page

FEED_PAGE = 50
REREAD_EVENTS = 30
ENDED = (GoalStatus.DONE, GoalStatus.CANCELLED)

Fetch = Callable[..., list[Event]]


@dataclass(frozen=True)
class Room:
    goal: Goal
    waiting: int
    last_active: datetime


@dataclass(frozen=True)
class Presence:
    agent: Agent
    working_on: list[Task]


@dataclass(frozen=True)
class Feed:
    entries: list[timeline.Entry]
    earlier: int | None
    latest: int


def room_page(
    context: AppContext,
    request: Request,
    session: Session,
    goal_id: UUID,
    *,
    before: int | None = None,
    after: int | None = None,
    rejected: Rejected | None = None,
) -> Response:
    now = context.now()
    goal = goals.get(session, goal_id)
    names = _names(session)
    held = [task for task in tasks.list_for_goal(session, goal_id) if tasks.is_held(task, now=now)]
    return render_page(
        request,
        session,
        "room.html" if after is None else "room_live.html",
        now=now,
        status_code=rejected.status_code if rejected else 200,
        goal=goal,
        rooms=_rooms(session),
        names=names,
        feed=_feed(partial(events.timeline, session, goal_id), names, before=before, after=after),
        before=before,
        present=[
            Presence(agent, [task for task in held if task.claimed_by == agent.id])
            for agent in goals.members(session, goal_id)
        ],
        pending=approvals.list_pending(session, goal_id),
        decisions_by_id={decision.id: decision for decision in approvals.list_decisions(session, goal_id)},
        notes=notes.list_for_goal(session, goal_id),
        rejected=rejected,
        back="room",
    )


def _names(session: Session) -> dict[UUID, str]:
    return {agent.id: agent.name for agent in agents.list_all(session)}


def _rooms(session: Session) -> list[Room]:
    waiting = Counter(approval.goal_id for approval in approvals.list_pending(session))
    rooms = [
        Room(goal, waiting[goal.id], events.timeline(session, goal.id, limit=1)[0].created_at)
        for goal in goals.list_all(session)
    ]
    rooms.sort(key=lambda room: room.last_active, reverse=True)
    return sorted(rooms, key=lambda room: room.goal.status in ENDED)


def _feed(fetch: Fetch, names: dict[UUID, str], *, before: int | None, after: int | None, reread: int = 0) -> Feed:
    if after is None:
        page = fetch(before=before, limit=FEED_PAGE + 1)
        found, more = page[:FEED_PAGE], len(page) > FEED_PAGE
    else:
        found, more = _newer(fetch, after - reread), False
    return Feed(
        entries=timeline.entries(found[::-1], names),
        earlier=found[-1].id if more else None,
        latest=max([after or 0, *(event.id for event in found)]),
    )


def _newer(fetch: Fetch, after: int) -> list[Event]:
    found: list[Event] = []
    while page := fetch(before=found[-1].id if found else None, limit=FEED_PAGE):
        new = [event for event in page if event.id > after]
        found += new
        if len(new) < len(page):
            break
    return found


def add_routes(router: APIRouter, context: AppContext) -> None:
    def all_rooms_page(request: Request, *, before: int | None = None, after: int | None = None) -> Response:
        with context.database.transaction() as session:
            names = _names(session)
            fetch = partial(events.recent, session)
            rooms = _rooms(session)
            return render_page(
                request,
                session,
                "room.html" if after is None else "room_live.html",
                now=context.now(),
                goal=None,
                rooms=rooms,
                goal_titles={room.goal.id: room.goal.title for room in rooms},
                names=names,
                feed=_feed(fetch, names, before=before, after=after, reread=REREAD_EVENTS),
                before=before,
            )

    @router.get("/rooms")
    def show_all_rooms(request: Request, before: int | None = None) -> Response:
        return all_rooms_page(request, before=before)

    @router.get("/rooms/live")
    def refresh_all_rooms(request: Request, after: int = 0) -> Response:
        return all_rooms_page(request, after=after)

    @router.get("/goals/{goal_id:uuid}/room")
    def show_room(request: Request, goal_id: UUID, before: int | None = None) -> Response:
        with context.database.transaction() as session:
            return room_page(context, request, session, goal_id, before=before)

    @router.get("/goals/{goal_id:uuid}/room/live")
    def refresh_room(request: Request, goal_id: UUID, after: int = 0) -> Response:
        with context.database.transaction() as session:
            return room_page(context, request, session, goal_id, after=after)

    @router.post("/goals/{goal_id:uuid}/room")
    def post_message(request: Request, goal_id: UUID, text: FormText = "") -> Response:
        try:
            with context.database.transaction() as session:
                updates.post_as_owner(session, goal_id, text, now=context.now())
        except NightshiftError as error:
            with context.database.transaction() as session:
                problem = rejected("message", error, text=text)
                return room_page(context, request, session, goal_id, rejected=problem)
        return redirect(request, f"/goals/{goal_id}/room")
