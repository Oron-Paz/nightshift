import math
from collections import defaultdict, deque
from datetime import datetime, timedelta
from threading import Lock
from typing import Any
from uuid import UUID

from mcp.server import MethodHandler, MethodMiddleware
from mcp.server.context import ServerRequestContext
from mcp.types import CallToolRequestParams, CallToolResult, Result, TextContent

from nightshift.context import AppContext
from nightshift.errors import Conflict, NightshiftError
from nightshift.mcp_server.auth import caller_id

WINDOW = timedelta(minutes=1)


class RateLimiter:
    def __init__(self, limit: int) -> None:
        self._limit = limit
        self._calls: defaultdict[UUID, deque[datetime]] = defaultdict(deque)
        self._lock = Lock()

    def check(self, agent_id: UUID, *, now: datetime) -> None:
        with self._lock:
            calls = self._calls[agent_id]
            while calls and calls[0] <= now - WINDOW:
                calls.popleft()
            if len(calls) >= self._limit:
                wait = math.ceil((calls[0] + WINDOW - now).total_seconds())
                raise Conflict(
                    f"Too many calls. The limit is {self._limit} per minute. Wait {wait} seconds, then try again."
                )
            calls.append(now)


class ToolCallLimit(MethodMiddleware):
    """Counts every tool call, including ones whose arguments are refused before the tool runs."""

    def __init__(self, context: AppContext) -> None:
        self._context = context
        self._limiter = RateLimiter(context.settings.rate_limit_per_minute)

    async def on_call_tool(
        self,
        ctx: ServerRequestContext[Any],
        params: CallToolRequestParams,
        call_next: MethodHandler[CallToolRequestParams, Result],
    ) -> Result:
        try:
            self._limiter.check(caller_id(), now=self._context.now())
        except NightshiftError as error:
            return CallToolResult(content=[TextContent(type="text", text=str(error))], is_error=True)
        return await call_next(ctx, params)
