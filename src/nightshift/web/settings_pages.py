from importlib.metadata import version
from typing import Annotated

from fastapi import APIRouter, Form, Request, Response
from sqlalchemy.orm import Session

from nightshift.context import AppContext
from nightshift.errors import NightshiftError
from nightshift.models import DecisionPolicy, Theme
from nightshift.services import preferences
from nightshift.web import connecting
from nightshift.web.forms import Rejected, redirect, rejected
from nightshift.web.templating import render_page


def add_routes(router: APIRouter, context: AppContext) -> None:
    def settings_page(request: Request, session: Session, problem: Rejected | None = None) -> Response:
        saved = preferences.get(session)
        return render_page(
            request,
            session,
            "settings.html",
            now=context.now(),
            status_code=problem.status_code if problem else 200,
            values=problem.values if problem else saved,
            instruction=connecting.standing_instruction(saved.check_in_hours),
            public_url=context.settings.public_url,
            mcp_url=context.settings.mcp_url,
            version=version("nightshift"),
            rejected=problem,
        )

    @router.get("/settings")
    def show_settings(request: Request) -> Response:
        with context.database.transaction() as session:
            return settings_page(request, session)

    @router.post("/settings")
    def save_settings(
        request: Request,
        theme: Annotated[Theme, Form()],
        check_in_hours: Annotated[int, Form()],
        decision_policy: Annotated[DecisionPolicy, Form()],
        requests_per_agent: Annotated[int, Form()],
        tasks_per_agent: Annotated[int, Form()],
        agent_wakes_per_day: Annotated[int, Form()],
        agents_write_guides: Annotated[bool, Form()] = False,
        show_link_previews: Annotated[bool, Form()] = False,
    ) -> Response:
        typed = {
            "theme": theme,
            "check_in_hours": check_in_hours,
            "decision_policy": decision_policy,
            "requests_per_agent": requests_per_agent,
            "tasks_per_agent": tasks_per_agent,
            "agents_write_guides": agents_write_guides,
            "agent_wakes_per_day": agent_wakes_per_day,
            "show_link_previews": show_link_previews,
        }
        try:
            with context.database.transaction() as session:
                preferences.save(session, **typed)
        except NightshiftError as error:
            with context.database.transaction() as session:
                return settings_page(request, session, rejected("settings", error, **typed))
        return redirect(request, "/settings", "Settings saved.")

    @router.get("/docs")
    def show_docs(request: Request) -> Response:
        with context.database.transaction() as session:
            return render_page(
                request,
                session,
                "docs.html",
                now=context.now(),
                kinds=connecting.KINDS,
                mcp_url=context.settings.mcp_url,
                saved=preferences.get(session),
            )
