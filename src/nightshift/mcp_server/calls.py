from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import UUID

from mcp.server.mcpserver.exceptions import ToolError
from sqlalchemy.orm import Session

from nightshift import waking
from nightshift.context import AppContext
from nightshift.errors import NightshiftError, NotFound
from nightshift.mcp_server.auth import NOT_CONNECTED, caller_id
from nightshift.models import Agent
from nightshift.services import idempotency, wakeups
from nightshift.services.wakeups import Ring


@dataclass(frozen=True)
class Call:
    session: Session
    agent: Agent
    now: datetime
    rings: list[Ring] = field(default_factory=list[Ring])

    def once(self, tool: str, key: str | None, request: dict[str, Any], action: Callable[[], str]) -> str:
        return idempotency.run(self.session, self.agent, key, {"tool": tool, **request}, action, now=self.now)

    def wake_others(self, goal_id: UUID, to: Sequence[UUID] = ()) -> None:
        self.rings.extend(wakeups.start_for_goal(self.session, goal_id, by=self.agent, to=to, now=self.now))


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
                call = Call(session, agent, now)
                yield call
        except NightshiftError as error:
            raise ToolError(str(error)) from error
        waking.ring_in_thread(self._context, call.rings)
