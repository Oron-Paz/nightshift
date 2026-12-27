from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import partial
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Form, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from nightshift import waking
from nightshift.context import AppContext
from nightshift.errors import NightshiftError
from nightshift.models import Event
from nightshift.services import (
    activity,
    agents,
    approvals,
    connections,
    events,
    goals,
    mentions,
    previews,
    updates,
    waits,
    wakeups,
)
from nightshift.web import timeline
from nightshift.web.forms import FormText, Rejected, redirect, rejected
from nightshift.web.templating import render_page

FEED_PAGE = 50

Fetch = Callable[..., list[Event]]


@dataclass(frozen=True)
class Feed:
    rows: Sequence[timeline.Entry | timeline.Run]
    resolved: list[timeline.Entry]
    earlier: int | None
    latest: int


def chat_page(
    context: AppContext,
    request: Request,
    session: Session,
    goal_id: UUID,
    *,
    before: int | None = None,
    after: int | None = None,
    shown_working: str = "",
    rejected: Rejected | None = None,
) -> Response:
    names = {agent.id: agent.name for agent in agents.list_all(session)}
    pending = approvals.list_pending(session, goal_id)
    members = [agent for agent in goals.members(session, goal_id) if not agent.revoked_at]
    bells = wakeups.by_agent(session)
    awake = wakeups.listening(session, now=context.now())
    connected = connections.by_agent(session, members, now=context.now())
    goal = goals.get(session, goal_id)
    working = waits.working(session, goal, now=context.now())
    working_key = ",".join(str(agent.id) for agent in working)
    doing = activity.lines(session, goal_id, now=context.now())
    screenshots = {
        agent_id: context.screenshots.of(agent_id, goal_id, said_at=line.said_at, now=context.now())
        for agent_id, line in doing.items()
    }
    return render_page(
        request,
        session,
        "goal_chat.html" if after is None else "chat_live.html",
        now=context.now(),
        status_code=rejected.status_code if rejected else 200,
        tab="chat",
        goal=goal,
        working=working,
        seen_by=[agent for agent in updates.seen_by(session, goal_id) if agent not in working],
        doing=doing,
        screenshots=screenshots,
        working_key=working_key,
        working_changed=working_key != shown_working,
        has_members=bool(members),
        looping=wakeups.is_looping(session, goal_id, now=context.now()),
        woken=[agent for agent in members if agent.id in bells and not bells[agent.id].last_problem],
        unreachable=[agent for agent in members if agent.id in bells and bells[agent.id].last_problem],
        listening=[agent for agent in members if agent.id in awake],
        unstarted=[agent for agent in members if not connected[agent.id].has_started],
        names=names,
        members=members,
        feed=_feed(partial(events.timeline, session, goal_id), names, before=before, after=after),
        before=before,
        pending=pending,
        waiting={str(approval.decision_id or approval.id): approval for approval in pending},
        decisions={str(decision.id): decision for decision in approvals.list_decisions(session, goal_id)},
        rejected=rejected,
    )


def _feed(fetch: Fetch, names: dict[UUID, str], *, before: int | None, after: int | None) -> Feed:
    if after is None:
        page = fetch(before=before, limit=FEED_PAGE + 1)
        found, more = page[:FEED_PAGE], len(page) > FEED_PAGE
    else:
        found, more = _newer(fetch, after), False
    entries = timeline.entries(found[::-1], names)
    if after is None:
        rows = timeline.folded(timeline.grouped(entries))
    elif found:
        shown_last = timeline.entries(fetch(before=found[-1].id, limit=1), names)
        rows = timeline.grouped([*shown_last, *entries])[len(shown_last) :]
    else:
        rows = entries
    return Feed(
        rows=rows,
        resolved=[entry for entry in entries if after is not None and (entry.is_verdict or entry.is_reply)],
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
    @router.get("/goals/{goal_id:uuid}")
    @router.get("/goals/{goal_id:uuid}/chat")
    def show_chat(request: Request, goal_id: UUID, before: int | None = None) -> Response:
        with context.database.transaction() as session:
            return chat_page(context, request, session, goal_id, before=before)

    @router.get("/goals/{goal_id:uuid}/chat/live")
    def refresh_chat(request: Request, goal_id: UUID, after: int = 0, working: str = "") -> Response:
        with context.database.transaction() as session:
            return chat_page(context, request, session, goal_id, after=after, shown_working=working)

    @router.get("/goals/{goal_id:uuid}/chat/links")
    def refresh_links(request: Request, goal_id: UUID, event: int = 0) -> Response:
        with context.database.transaction() as session:
            entry = timeline.entries([events.get(session, goal_id, event)], {})[0]
            return render_page(request, session, "live/link_cards.html", now=context.now(), entry=entry)

    @router.get("/previews/{preview_id:uuid}/picture")
    def show_picture(preview_id: UUID) -> Response:
        with context.database.transaction() as session:
            data, media_type = previews.picture(session, preview_id)
        return Response(data, media_type=media_type, headers={"Cache-Control": "private, max-age=86400"})

    @router.post("/goals/{goal_id:uuid}/chat")
    def post_message(
        request: Request,
        goal_id: UUID,
        background: BackgroundTasks,
        text: FormText = "",
        answers: Annotated[UUID | None, Form()] = None,
    ) -> Response:
        try:
            with context.database.transaction() as session:
                message = updates.post_as_owner(session, goal_id, text, answers=answers, now=context.now())
                event_id = message.id
                rings = wakeups.start_for_goal(session, goal_id, to=mentions.addressed(message), now=context.now())
        except NightshiftError as error:
            with context.database.transaction() as session:
                return chat_page(context, request, session, goal_id, rejected=rejected("message", error, text=text))
        waking.ring_later(context, background, rings)
        if request.headers.get("accept") == "application/json":
            return JSONResponse({"id": event_id})
        return redirect(request, f"/goals/{goal_id}/chat?sent=1")
