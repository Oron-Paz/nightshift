from typing import Annotated
from uuid import UUID

import anyio
from fastapi import APIRouter, Header, Request, Response
from fastapi.responses import PlainTextResponse

from nightshift.context import AppContext
from nightshift.errors import NotFound
from nightshift.screenshots import MAX_BYTES, MAX_SIDE, Upload, read_picture
from nightshift.services import activity

UPLOAD_SECONDS = 30
CARRY_ON = "Carry on with your work without the screenshot.\n"
USED = f"This key has expired or was already used. {CARRY_ON}"
TOO_SLOW = f"The screenshot took too long. {CARRY_ON}"
NOT_A_PICTURE = f"That isn't a whole PNG, JPEG or WebP picture of at most {MAX_SIDE} pixels a side. {CARRY_ON}"
MOVED_ON = f"You've moved on since you asked for this key. {CARRY_ON}"


def create_upload_router(context: AppContext) -> APIRouter:
    """The one address an agent can use without its token. The key it asks for works once, for one line of one agent."""
    router = APIRouter(max_body_size=MAX_BYTES)

    @router.post("/screenshots")
    async def upload_screenshot(request: Request, upload_key: Annotated[str, Header()] = "") -> Response:
        upload = context.screenshots.redeem(upload_key, now=context.now())
        if upload is None:
            return PlainTextResponse(USED, status_code=404)
        try:
            with anyio.fail_after(UPLOAD_SECONDS):
                data = await request.body()
        except TimeoutError:
            return PlainTextResponse(TOO_SLOW, status_code=408)
        picture = read_picture(data)
        if picture is None:
            return PlainTextResponse(NOT_A_PICTURE, status_code=415)
        if not await anyio.to_thread.run_sync(_still_shown, upload):
            return PlainTextResponse(MOVED_ON, status_code=409)
        context.screenshots.keep(upload, picture, now=context.now())
        return PlainTextResponse("The owner can see your screenshot now.\n")

    def _still_shown(upload: Upload) -> bool:
        with context.database.transaction() as session:
            line = activity.lines(session, upload.goal_id, now=context.now()).get(upload.agent_id)
            return line is not None and line.said_at == upload.said_at

    return router


def add_routes(router: APIRouter, context: AppContext) -> None:
    @router.get("/goals/{goal_id:uuid}/agents/{agent_id:uuid}/screenshot")
    def show_screenshot(goal_id: UUID, agent_id: UUID) -> Response:
        now = context.now()
        with context.database.transaction() as session:
            line = activity.lines(session, goal_id, now=now).get(agent_id)
        shot = context.screenshots.of(agent_id, goal_id, said_at=line.said_at, now=now) if line else None
        if shot is None:
            raise NotFound("No such screenshot.")
        return Response(shot.picture.data, media_type=shot.picture.media_type)
