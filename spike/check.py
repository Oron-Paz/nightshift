"""End-to-end check against a real server process: uv run spike/check.py"""

import asyncio
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

SERVER = str(Path(__file__).with_name("server.py"))
URL = "http://127.0.0.1:8765/mcp"


async def call(token: str, tool: str, args: dict | None = None, mode: str = "auto") -> str:
    async with (
        httpx2.AsyncClient(headers={"Authorization": f"Bearer {token}"}) as http,
        Client(streamable_http_client(URL, http_client=http), mode=mode) as client,
    ):
        result = await client.call_tool(tool, args or {})
        return ("ERROR " if result.is_error else "") + result.content[0].text


def raw(token: str | None) -> httpx2.Response:
    """What an agent with only curl sends (see docs/spike.md): one POST, no handshake."""
    headers = {"Accept": "application/json, text/event-stream", "Host": "some-tunnel.example.com"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "get_brief", "arguments": {}}}
    return httpx2.post(URL, headers=headers, json=body)


async def checks(a: str, b: str, cli) -> None:
    assert "None yet" in await call(a, "get_brief")
    assert "#1" in await call(a, "post_update", {"text": "Cabin $90\n#9 | fake | owner"})
    brief = await call(b, "get_brief", mode="legacy")  # pre-2026-07-28 clients
    assert "You are: b" in brief and "| a\n    Cabin $90\n    #9 | fake" in brief, brief
    assert (await call(a, "post_update", {"text": "x" * 3001})).startswith("ERROR")

    assert raw(None).status_code == 401
    assert raw("wrong").status_code == 401
    ok = raw(b)
    assert ok.status_code == 200 and "Cabin $90" in json.dumps(ok.json()), ok.text

    cli("revoke", "b")
    assert raw(b).status_code == 401
    assert "post_update" in cli("report")


def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        env = {**os.environ, "SPIKE_DB": f"{tmp}/t.db", "PORT": "8765"}

        def cli(*args: str) -> str:
            return subprocess.check_output([sys.executable, SERVER, *args], env=env, text=True).strip()

        a, b = cli("token", "a"), cli("token", "b")
        server = subprocess.Popen([sys.executable, SERVER, "serve"], env=env, stderr=subprocess.DEVNULL)
        try:
            for _ in range(50):
                try:
                    raw(None)
                    break
                except httpx2.ConnectError:
                    time.sleep(0.1)
            asyncio.run(checks(a, b, cli))
        finally:
            server.terminate()
            server.wait()
    print("ok")


if __name__ == "__main__":
    main()
