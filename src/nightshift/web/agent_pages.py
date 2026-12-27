from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Request, Response
from sqlalchemy.orm import Session

from nightshift import waking
from nightshift.context import AppContext
from nightshift.errors import NightshiftError, NotFound
from nightshift.models import Agent
from nightshift.services import agents, goals, preferences, wakeups
from nightshift.web import connecting
from nightshift.web.forms import FormText, Rejected, redirect, rejected
from nightshift.web.templating import render_page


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
            listening=wakeups.listening(session, now=context.now()),
            rejected=problem,
            mcp_url=mcp_url,
            instruction=connecting.standing_instruction(preferences.get(session).check_in_hours),
        )

    def token_page(request: Request, session: Session, agent: Agent, token: str, *, rotated: bool) -> Response:
        response = render_page(
            request,
            session,
            "agent_token.html",
            now=context.now(),
            agent=agent,
            kind=connecting.kind_named(agent.kind),
            token=token,
            rotated=rotated,
            mcp_url=mcp_url,
            instruction=connecting.standing_instruction(preferences.get(session).check_in_hours),
        )
        response.headers["Cache-Control"] = "no-store"
        return response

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
        try:
            with context.database.transaction() as session:
                agent, token = agents.create(session, name, kind, now=context.now())
                return token_page(request, session, agent, token, rotated=False)
        except NightshiftError as error:
            with context.database.transaction() as session:
                return agents_page(request, session, rejected("agent", error, name=name, kind=kind))

    @router.post("/agents/{agent_id:uuid}/rotate")
    def rotate_token(request: Request, agent_id: UUID) -> Response:
        try:
            with context.database.transaction() as session:
                agent, token = agents.rotate_token(session, agent_id)
                return token_page(request, session, agent, token, rotated=True)
        except NightshiftError as error:
            with context.database.transaction() as session:
                return agents_page(request, session, rejected("agents", error))

    @router.post("/agents/{agent_id:uuid}/revoke")
    def revoke_agent(request: Request, agent_id: UUID) -> Response:
        with context.database.transaction() as session:
            agent = agents.revoke(session, agent_id, now=context.now())
        return redirect(request, "/agents", f"{agent.name} is revoked and can't connect any more.")
