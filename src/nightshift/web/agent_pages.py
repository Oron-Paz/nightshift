from dataclasses import replace
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Form, Request, Response
from sqlalchemy.orm import Session

from nightshift import waking
from nightshift.context import AppContext
from nightshift.errors import NightshiftError, NotFound
from nightshift.models import Agent, GoalStatus
from nightshift.services import agents, connections, goals, invites, preferences, wakeups
from nightshift.web import connecting, joining
from nightshift.web.forms import FormText, Rejected, redirect, rejected
from nightshift.web.templating import render_page

CONNECTING_KEY = "connecting"


def add_routes(router: APIRouter, context: AppContext) -> None:
    mcp_url = context.settings.mcp_url

    def agents_page(request: Request, session: Session, problem: Rejected | None = None) -> Response:
        everyone = agents.list_all(session)
        return render_page(
            request,
            session,
            "agents.html",
            now=context.now(),
            status_code=problem.status_code if problem else 200,
            active=[
                (agent, connecting.kind_named(agent.kind), len(goals.list_for_agent(session, agent)))
                for agent in everyone
                if not agent.revoked_at
            ],
            revoked=[agent for agent in everyone if agent.revoked_at],
            kinds=connecting.KINDS,
            wakeups=wakeups.by_agent(session),
            connections=connections.by_agent(session, everyone, now=context.now()),
            rejected=problem,
        )

    def connect_page(
        request: Request,
        session: Session,
        agent: Agent,
        *,
        live: bool = False,
        problem: Rejected | None = None,
        **secret: str,
    ) -> Response:
        if agent.revoked_at:
            raise NotFound("This agent is revoked.")
        kind = connecting.kind_named(agent.kind)
        connection = connections.of(session, agent, now=context.now())
        start_message = connecting.start_message(preferences.get(session).check_in_hours)
        if not live:
            request.session[CONNECTING_KEY] = str(agent.id)
        return render_page(
            request,
            session,
            "connection_live.html" if live else "agent_connect.html",
            now=context.now(),
            status_code=problem.status_code if problem else 200,
            agent=agent,
            kind=kind,
            steps=[
                replace(
                    step,
                    link=step.link and connecting.filled(step.link, mcp_url, step.copy),
                    copy=connecting.filled(step.copy, mcp_url),
                )
                for step in kind.steps
            ],
            connection=connection,
            goals=goals.list_for_agent(session, agent),
            other_goals=[goal for goal in goals.list_all(session) if goal.status == GoalStatus.ACTIVE],
            start_message=start_message,
            start_link=kind.start_link and connecting.filled(kind.start_link, mcp_url, start_message),
            mcp_url=mcp_url,
            rejected=problem,
            **secret,
        )

    def invite_page(request: Request, session: Session, agent: Agent) -> Response:
        invite, code = invites.create(session, agent.id, now=context.now())
        hours = preferences.get(session).check_in_hours
        message = joining.message(context.settings.public_url, code, invite.expires_at, hours)
        return connect_page(request, session, agent, message=message)

    @router.get("/agents/{agent_id:uuid}")
    def show_agent(request: Request, agent_id: UUID) -> Response:
        with context.database.transaction() as session:
            return connect_page(request, session, agents.get(session, agent_id))

    @router.get("/agents/{agent_id:uuid}/live")
    def refresh_agent(request: Request, agent_id: UUID, shown: str = "") -> Response:
        with context.database.transaction() as session:
            agent = agents.get(session, agent_id)
            if not agent.revoked_at and connections.of(session, agent, now=context.now()).stage == shown:
                return Response(status_code=204)
            return connect_page(request, session, agent, live=True)

    @router.post("/agents/{agent_id:uuid}/invite")
    def invite_agent(request: Request, agent_id: UUID) -> Response:
        with context.database.transaction() as session:
            return invite_page(request, session, active_agent(session, agent_id))

    @router.post("/agents/{agent_id:uuid}/invite/cancel")
    def cancel_invite(request: Request, agent_id: UUID) -> Response:
        with context.database.transaction() as session:
            invites.cancel(session, agent_id)
        return redirect(request, f"/agents/{agent_id}", "Cancelled. That message doesn't work any more.")

    @router.post("/agents/{agent_id:uuid}/token")
    def show_token(request: Request, agent_id: UUID) -> Response:
        with context.database.transaction() as session:
            agent, token = agents.rotate_token(session, active_agent(session, agent_id).id)
            return connect_page(request, session, agent, token=token)

    @router.post("/agents/{agent_id:uuid}/goals")
    def join_goal(request: Request, agent_id: UUID, goal_id: Annotated[UUID, Form()]) -> Response:
        try:
            with context.database.transaction() as session:
                goals.add_agent(session, goal_id, agent_id, now=context.now())
        except NightshiftError as error:
            with context.database.transaction() as session:
                return connect_page(request, session, agents.get(session, agent_id), problem=rejected("goal", error))
        return redirect(request, f"/agents/{agent_id}", "Added to the goal.")

    def active_agent(session: Session, agent_id: UUID) -> Agent:
        agent = agents.get(session, agent_id)
        if agent.revoked_at:
            raise NotFound("This agent is revoked.")
        return agent

    def wake_page(request: Request, session: Session, agent_id: UUID, problem: Rejected | None = None) -> Response:
        agent = agents.get(session, agent_id)
        kind = connecting.kind_named(agent.kind)
        if agent.revoked_at or not kind.wake:
            raise NotFound("This agent can't be woken.")
        return render_page(
            request,
            session,
            "agent_wake.html",
            now=context.now(),
            status_code=problem.status_code if problem else 200,
            agent=agent,
            kind=kind,
            wakeup=wakeups.by_agent(session).get(agent.id),
            instruction=connecting.WAKE_INSTRUCTION,
            daily=preferences.get(session).agent_wakes_per_day,
            rejected=problem,
        )

    @router.get("/agents/{agent_id:uuid}/wake")
    def show_wake(request: Request, agent_id: UUID) -> Response:
        with context.database.transaction() as session:
            return wake_page(request, session, agent_id)

    @router.post("/agents/{agent_id:uuid}/wake")
    def save_wake(request: Request, agent_id: UUID, url: FormText = "", key: FormText = "") -> Response:
        try:
            with context.database.transaction() as session:
                wakeups.save(session, agent_id, url, key, secret=context.settings.secret_key, now=context.now())
        except NightshiftError as error:
            with context.database.transaction() as session:
                return wake_page(request, session, agent_id, rejected("wake", error, url=url))
        return redirect(request, f"/agents/{agent_id}/wake", "Saved. Choose Wake it now to try it.")

    @router.post("/agents/{agent_id:uuid}/wake/test")
    def test_wake(request: Request, agent_id: UUID, background: BackgroundTasks) -> Response:
        with context.database.transaction() as session:
            ring = wakeups.start_for_agent(session, agent_id, now=context.now())
        waking.ring_later(context, background, [ring])
        return redirect(
            request, f"/agents/{agent_id}/wake", "Waking it now. Reload in a few seconds to see if it worked."
        )

    @router.post("/agents/{agent_id:uuid}/wake/stop")
    def stop_wake(request: Request, agent_id: UUID) -> Response:
        with context.database.transaction() as session:
            wakeups.remove(session, agent_id)
        return redirect(request, "/agents", "Turned off, and the key was deleted.")

    @router.get("/agents")
    def list_agents(request: Request) -> Response:
        with context.database.transaction() as session:
            return agents_page(request, session)

    @router.post("/agents")
    def create_agent(request: Request, name: FormText = "", kind: FormText = "") -> Response:
        known = connecting.kind_named(kind)
        try:
            with context.database.transaction() as session:
                wanted = name if name.strip() else agents.free_name(session, known.nickname)
                agent, _ = agents.create(session, wanted, kind, now=context.now())
                if not known.steps:
                    return invite_page(request, session, agent)
                return redirect(request, f"/agents/{agent.id}")
        except NightshiftError as error:
            with context.database.transaction() as session:
                return agents_page(request, session, rejected("agent", error, name=name, kind=kind))

    @router.post("/agents/{agent_id:uuid}/rotate")
    def sign_out(request: Request, agent_id: UUID) -> Response:
        try:
            with context.database.transaction() as session:
                agents.rotate_token(session, agent_id)
        except NightshiftError as error:
            with context.database.transaction() as session:
                return agents_page(request, session, rejected("agents", error))
        return redirect(request, f"/agents/{agent_id}", "Signed out. Connect it again below.")

    @router.post("/agents/{agent_id:uuid}/revoke")
    def revoke_agent(request: Request, agent_id: UUID) -> Response:
        with context.database.transaction() as session:
            agent = agents.revoke(session, agent_id, now=context.now())
        return redirect(request, "/agents", f"{agent.name} is revoked and can't connect any more.")
