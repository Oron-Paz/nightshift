from fastapi import APIRouter, Request, Response
from sqlalchemy.orm import Session

from nightshift.context import AppContext
from nightshift.models import GoalStatus
from nightshift.services import agents, approvals, connections, events, goals, visits
from nightshift.web import progress, recap
from nightshift.web.forms import Rejected, redirect
from nightshift.web.templating import render_page

ORDER = (GoalStatus.ACTIVE, GoalStatus.PAUSED, GoalStatus.DONE, GoalStatus.CANCELLED)
ENDED = (GoalStatus.DONE, GoalStatus.CANCELLED)


def home_page(
    context: AppContext, request: Request, session: Session, *, live: bool = False, rejected: Rejected | None = None
) -> Response:
    now = context.now()
    everyone = agents.list_all(session)
    names = {agent.id: agent.name for agent in everyone}
    connected = connections.by_agent(session, everyone, now=now)
    pending = approvals.list_pending(session)
    missed = None if live else recap.build(session, names, now=now)
    waiting = [approval.goal_id for approval in pending]
    rows = [progress.of_goal(session, goal, waiting.count(goal.id), now=now) for goal in goals.list_all(session)]
    rows.sort(key=lambda row: (row.waiting == 0, ORDER.index(GoalStatus(row.goal.status))))
    decisions = [decision for goal_id in set(waiting) for decision in approvals.list_decisions(session, goal_id)]
    return render_page(
        request,
        session,
        "home_live.html" if live else "home.html",
        now=now,
        status_code=rejected.status_code if rejected else 200,
        current=[row for row in rows if row.goal.status not in ENDED],
        ended=[row for row in rows if row.goal.status in ENDED],
        has_agents=any(not agent.revoked_at for agent in everyone),
        unstarted=[
            (agent, connected[agent.id])
            for agent in everyone
            if agent.id in connected and not connected[agent.id].has_started
        ],
        pending=pending,
        names=names,
        goal_titles={row.goal.id: row.goal.title for row in rows},
        decisions_by_id={decision.id: decision for decision in decisions},
        latest=progress.latest(events.recent(session, limit=progress.EVENTS_SEARCHED), names),
        recap=missed,
        rejected=rejected,
        back="home",
    )


def add_routes(router: APIRouter, context: AppContext) -> None:
    @router.get("/")
    def show_home(request: Request) -> Response:
        with context.database.transaction() as session:
            return home_page(context, request, session)

    @router.get("/live")
    def refresh_home(request: Request) -> Response:
        with context.database.transaction() as session:
            return home_page(context, request, session, live=True)

    @router.get("/recap")
    def refresh_recap(request: Request) -> Response:
        """Asked for when the owner leaves or comes back to an open Home tab, which are both signs that they're here."""
        with context.database.transaction() as session:
            now = context.now()
            visits.record(session, now=now)
            names = {agent.id: agent.name for agent in agents.list_all(session)}
            return render_page(
                request,
                session,
                "live/recap.html",
                now=now,
                recap=recap.build(session, names, now=now),
                goal_titles={goal.id: goal.title for goal in goals.list_all(session)},
            )

    @router.post("/recap/dismiss")
    def dismiss_recap(request: Request) -> Response:
        with context.database.transaction() as session:
            visits.dismiss_recap(session)
        return redirect(request, "/")
