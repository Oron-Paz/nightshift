from fastapi import APIRouter

from nightshift.context import AppContext
from nightshift.web import agent_pages, approval_pages, goal_pages, login_pages, note_pages, room_pages
from nightshift.web.auth import CsrfProtected, OwnerOnly
from nightshift.web.forms import PageRoute

MAX_BODY_BYTES = 128 * 1024


def create_router(context: AppContext) -> APIRouter:
    public = APIRouter(route_class=PageRoute, dependencies=[CsrfProtected])
    login_pages.add_routes(public, context)

    private = APIRouter(route_class=PageRoute, dependencies=[OwnerOnly, CsrfProtected])
    goal_pages.add_routes(private, context)
    room_pages.add_routes(private, context)
    approval_pages.add_routes(private, context)
    note_pages.add_routes(private, context)
    agent_pages.add_routes(private, context)

    router = APIRouter(max_body_size=MAX_BODY_BYTES)
    router.include_router(public)
    router.include_router(private)
    return router
