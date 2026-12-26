from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from mcp.server.mcpserver.exceptions import ToolError
from sqlalchemy.orm import Session

from nightshift.context import AppContext
from nightshift.errors import NightshiftError, NotFound
from nightshift.mcp_server.auth import NOT_CONNECTED, caller_id
from nightshift.models import Agent
from nightshift.services import idempotency


@dataclass(frozen=True)
class Call:
    session: Session
    agent: Agent
    now: datetime

    def once(self, tool: str, key: str | None, request: dict[str, Any], action: Callable[[], str]) -> str:
        return idempotency.run(self.session, self.agent, key, {"tool": tool, **request}, action, now=self.now)


class Calls:
    def __init__(self, context: AppContext) -> None:
        self._context = context

    @contextmanager
    def begin(self) -> Iterator[Call]:
        now = self._context.now()
        try:
            with self._context.database.transaction() as session:
                agent = session.get(Agent, caller_id())
                if agent is None or agent.revoked_at:
                    raise NotFound(NOT_CONNECTED)
                yield Call(session, agent, now)
        except NightshiftError as error:
            raise ToolError(str(error)) from error
