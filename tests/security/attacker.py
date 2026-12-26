import re
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from fastapi.testclient import TestClient
from httpx2 import Response

from nightshift.models import Agent

ACCEPT = {"Accept": "application/json, text/event-stream"}
QUOTED = re.compile(r"«[^«»]*»")


@dataclass(frozen=True)
class Reply:
    response: Response

    @property
    def refused(self) -> bool:
        body = self.response.json()
        return "error" in body or bool(body["result"].get("isError"))

    @property
    def text(self) -> str:
        body = self.response.json()
        return body["error"]["message"] if "error" in body else body["result"]["content"][0]["text"]


@dataclass(frozen=True)
class Caller:
    web: TestClient
    agent: Agent
    token: str

    @property
    def id(self) -> UUID:
        return self.agent.id

    @property
    def headers(self) -> dict[str, str]:
        return {**ACCEPT, "Authorization": f"Bearer {self.token}"}

    def call(
        self, tool: str, *, headers: dict[str, str] | None = None, meta: dict[str, Any] | None = None, **arguments: Any
    ) -> Reply:
        params = {"name": tool, "arguments": arguments} | ({"_meta": meta} if meta else {})
        body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": params}
        return Reply(self.web.post("/mcp", json=body, headers=self.headers | (headers or {})))

    def do(self, tool: str, **arguments: Any) -> str:
        reply = self.call(tool, **arguments)
        assert not reply.refused, reply.text
        return reply.text

    def brief(self, goal_id: object) -> str:
        return self.do("get_brief", goal_id=str(goal_id))

    def add_task(self, goal_id: object, title: str, details: str = "") -> str:
        reply = self.do("add_task", goal_id=str(goal_id), title=title, details=details)
        return reply.split()[2].rstrip(".")


def outside_quotes(text: str) -> str:
    return QUOTED.sub("«»", text)
