from collections.abc import Callable, Sequence
from functools import partial
from typing import Any
from uuid import UUID

import anyio
from mcp.server.context import CallNext, HandlerResult, ServerRequestContext
from mcp.server.extension import Extension, MethodBinding, ToolBinding
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.mcpserver.server import require_client_extension
from mcp.shared.exceptions import MCPError
from mcp.types import (
    INTERNAL_ERROR,
    INVALID_PARAMS,
    CallToolRequestParams,
    CallToolResult,
    RequestParams,
    TextContent,
    ToolAnnotations,
)

from nightshift import limits
from nightshift.context import AppContext
from nightshift.errors import NightshiftError
from nightshift.mcp_server.auth import caller_id
from nightshift.mcp_server.calls import Calls
from nightshift.mcp_server.rate_limit import RateLimiter
from nightshift.models import Wait, WaitStatus
from nightshift.services import waits

TASKS = "io.modelcontextprotocol/tasks"
MODERN = frozenset({"2026-07-28"})
WAIT_FOR_NEWS = "wait_for_news"
POLL_MILLISECONDS = 3000
HOLD_SECONDS = 45
HOLD_CHECK_SECONDS = 2
NOTHING_YET = "Nothing new yet. Stop here, unless the owner asked you to stay in the conversation."
DESCRIPTION = (
    "Wait until something is new on your goals, such as a message from the owner or another agent's result. "
    "Call it when you have nothing useful left to do. If your app can wait in the background, it tells you when "
    "there's news. Otherwise it answers within a minute. Don't call it again while you're still waiting."
)


class TaskParams(RequestParams):
    task_id: str


class Waiting(Extension):
    """Lets an agent wait for news as an MCP task, so its app can bring it back when there is some."""

    identifier = TASKS

    def __init__(self, context: AppContext) -> None:
        self._context = context
        self._calls = Calls(context)
        self._limiter = RateLimiter(context.settings.rate_limit_per_minute)

    def tools(self) -> Sequence[ToolBinding]:
        hints = ToolAnnotations(
            read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False
        )
        options = {
            "title": "Wait for news",
            "description": DESCRIPTION,
            "annotations": hints,
            "structured_output": False,
        }
        return [ToolBinding(self.wait_for_news, kwargs=options)]

    def methods(self) -> Sequence[MethodBinding]:
        return [
            MethodBinding("tasks/get", TaskParams, self._get, MODERN),
            MethodBinding("tasks/cancel", TaskParams, self._cancel, MODERN),
        ]

    async def intercept_tool_call(
        self, params: CallToolRequestParams, ctx: ServerRequestContext[Any, Any], call_next: CallNext
    ) -> HandlerResult:
        capabilities = ctx.session.client_capabilities
        takes_tasks = ctx.protocol_version in MODERN and TASKS in ((capabilities and capabilities.extensions) or {})
        if params.name != WAIT_FOR_NEWS or not takes_tasks:
            return await call_next(ctx)
        try:
            wait = await anyio.to_thread.run_sync(self._start)
        except ToolError as error:
            return _said(str(error), is_error=True)
        if wait.status == WaitStatus.COMPLETED:
            return _said(wait.reply)
        return {"resultType": "task", **_described(wait)}

    async def wait_for_news(self) -> str:
        wait = await anyio.to_thread.run_sync(partial(self._start, held=True))
        with anyio.move_on_after(HOLD_SECONDS):
            while wait.status == WaitStatus.WORKING:
                await anyio.sleep(HOLD_CHECK_SECONDS)
                wait = await anyio.to_thread.run_sync(self._with_wait, waits.poll, wait.id)
        if wait.status == WaitStatus.COMPLETED:
            return wait.reply
        await anyio.to_thread.run_sync(self._with_wait, waits.cancel, wait.id)
        return NOTHING_YET

    async def _get(self, ctx: ServerRequestContext[Any, Any], params: TaskParams) -> HandlerResult:
        wait = await self._found(ctx, params, waits.poll)
        described = _described(wait)
        return (
            described | {"result": _said(wait.reply).model_dump(by_alias=True, exclude_none=True)}
            if wait.status == WaitStatus.COMPLETED
            else described
        )

    async def _cancel(self, ctx: ServerRequestContext[Any, Any], params: TaskParams) -> HandlerResult:
        await self._found(ctx, params, waits.cancel)
        return {}

    async def _found(
        self, ctx: ServerRequestContext[Any, Any], params: TaskParams, action: Callable[..., Wait]
    ) -> Wait:
        require_client_extension(ctx, TASKS)
        try:
            self._limiter.check(caller_id(), now=self._context.now())
        except NightshiftError as error:
            raise MCPError(code=INTERNAL_ERROR, message=str(error)) from error
        try:
            return await anyio.to_thread.run_sync(self._with_wait, action, UUID(params.task_id))
        except (ValueError, ToolError) as error:
            raise MCPError(code=INVALID_PARAMS, message="Failed to retrieve task: Task not found") from error

    def _start(self, *, held: bool = False) -> Wait:
        with self._calls.begin() as call:
            return waits.start(call.session, call.agent, held=held, now=call.now)

    def _with_wait(self, action: Callable[..., Wait], wait_id: UUID) -> Wait:
        with self._calls.begin() as call:
            return action(call.session, call.agent, wait_id, now=call.now)


def _said(text: str, *, is_error: bool = False) -> CallToolResult:
    return CallToolResult(content=[TextContent(type="text", text=text)], is_error=is_error)


def _described(wait: Wait) -> dict[str, Any]:
    return {
        "taskId": str(wait.id),
        "status": wait.status,
        "createdAt": wait.created_at.isoformat(),
        "lastUpdatedAt": (wait.finished_at or wait.created_at).isoformat(),
        "ttlMs": int(limits.WAIT_KEPT.total_seconds() * 1000),
        "pollIntervalMs": POLL_MILLISECONDS,
    }
