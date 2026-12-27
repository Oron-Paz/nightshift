import signal
import socket
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import httpx2

SERVE = "import sys; from nightshift.cli import main; sys.argv = ['nightshift', 'serve', '--port', '{port}']; main()"


def test_the_server_stops_while_an_agent_waits_for_news(database_url, database, make_agent, tmp_path):
    _, token = make_agent("Muse")
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    environment = {
        "NIGHTSHIFT_DATABASE_URL": database_url,
        "NIGHTSHIFT_OWNER_PASSWORD": "p" * 12,
        "NIGHTSHIFT_SECRET_KEY": "s" * 32,
    }
    server = subprocess.Popen([sys.executable, "-c", SERVE.format(port=port)], env=environment, cwd=tmp_path)
    address = f"http://127.0.0.1:{port}"
    with ThreadPoolExecutor(1) as pool:
        try:
            _until_ready(address)
            waiting = pool.submit(_wait_for_news, address, token)
            time.sleep(1)
            assert not waiting.done()
            server.send_signal(signal.SIGTERM)
            server.wait(timeout=9)
        finally:
            server.kill()


def _until_ready(address: str) -> None:
    for _ in range(200):
        try:
            if httpx2.get(f"{address}/healthz").is_success:
                return
        except httpx2.HTTPError:
            time.sleep(0.1)
    raise AssertionError("The server never started.")


def _wait_for_news(address: str, token: str) -> None:
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "wait_for_news", "arguments": {}}}
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json, text/event-stream"}
    httpx2.post(f"{address}/mcp", json=body, headers=headers, timeout=60)
