import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime
from random import Random
from typing import Any

import httpx2
from fastapi import FastAPI
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.types import TextContent


class Refused(Exception):
    pass


class Crash(Exception):
    pass


@dataclass(frozen=True)
class Faults:
    lost_response: float = 0
    sent_twice: float = 0
    crash_holding_claim: float = 0


@dataclass(frozen=True)
class Call:
    at: datetime
    agent: str
    tool: str
    arguments: dict[str, Any]
    reply: str
    refused: bool


@dataclass
class Toolbox:
    agent: str
    client: Client
    rng: Random
    faults: Faults
    tick: Callable[[], datetime]
    calls: list[Call]
    log: Callable[[str], None]
    keys: int = field(default=0)

    async def call(self, tool: str, **arguments: Any) -> str:
        if tool == "get_brief":
            return self._read(await self._send(tool, arguments))

        arguments["idempotency_key"] = f"{self.rng.getrandbits(64):016x}"
        roll = self.rng.random()
        if roll < self.faults.lost_response:
            await self._send(tool, arguments)
            self.log(f"lost the response to {tool} and retried")
            call = await self._send(tool, arguments)
        elif roll < self.faults.lost_response + self.faults.sent_twice:
            self.log(f"sent {tool} twice at once")
            call, _ = await asyncio.gather(self._send(tool, arguments), self._send(tool, arguments))
        else:
            call = await self._send(tool, arguments)
        reply = self._read(call)
        if tool == "claim_task" and self.rng.random() < self.faults.crash_holding_claim:
            raise Crash
        return reply

    async def _send(self, tool: str, arguments: dict[str, Any]) -> Call:
        at = self.tick()
        result = await self.client.call_tool(tool, arguments)
        content = result.content[0]
        assert isinstance(content, TextContent)
        call = Call(at, self.agent, tool, arguments, content.text, bool(result.is_error))
        self.calls.append(call)
        return call

    def _read(self, call: Call) -> str:
        if call.refused:
            self.log(f"was refused {call.tool}: {call.reply}")
            raise Refused(call.reply)
        return call.reply


@asynccontextmanager
async def connect(app: FastAPI, url: str, token: str) -> AsyncIterator[Client]:
    async with (
        httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app), headers={"Authorization": f"Bearer {token}"}
        ) as http,
        Client(streamable_http_client(url, http_client=http)) as client,
    ):
        yield client
