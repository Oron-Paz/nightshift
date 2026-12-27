from fastapi import APIRouter, Depends, Request

from nightshift.context import AppContext
from nightshift.services import visits
from nightshift.web import (
    agent_pages,
    approval_pages,
    chat_pages,
    context_pages,
    goal_pages,
    home_pages,
    join_pages,
    login_pages,
    screenshot_pages,
    search_pages,
    settings_pages,
)
from nightshift.web.auth import CsrfProtected, OwnerOnly
from nightshift.web.forms import PageRoute

MAX_BODY_BYTES = 128 * 1024


def create_router(context: AppContext) -> APIRouter:
    def record_visit(request: Request) -> None:
        by_itself = "hx-request" in request.headers or "sec-purpose" in request.headers
        if not by_itself:
            with context.database.transaction() as session:
                visits.record(session, now=context.now())

    public = APIRouter(route_class=PageRoute, dependencies=[CsrfProtected])
    login_pages.add_routes(public, context)

    private = APIRouter(route_class=PageRoute, dependencies=[OwnerOnly, CsrfProtected, Depends(record_visit)])
    home_pages.add_routes(private, context)
    goal_pages.add_routes(private, context)
    chat_pages.add_routes(private, context)
    screenshot_pages.add_routes(private, context)
    approval_pages.add_routes(private, context)
    context_pages.add_routes(private, context)
    agent_pages.add_routes(private, context)
    settings_pages.add_routes(private, context)
    search_pages.add_routes(private, context)

    router = APIRouter(max_body_size=MAX_BODY_BYTES)
    router.include_router(join_pages.create_router(context))
    router.include_router(public)
    router.include_router(private)
    return router
