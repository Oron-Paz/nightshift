from threading import Thread

import anyio
import httpx2
from fastapi import BackgroundTasks

from nightshift import outbound, vault
from nightshift.context import AppContext
from nightshift.errors import Invalid
from nightshift.services import wakeups
from nightshift.services.wakeups import Ring

TIMEOUT_SECONDS = 15
MESSAGE = "Something is new on one of your goals in NightShift. Call get_brief to see it."
UNREACHABLE = "The address couldn't be reached."
PROBLEMS = {
    400: "The request was refused. Check that the routine isn't paused.",
    401: "The key wasn't accepted. Make a new one and save it here.",
    403: "This account isn't allowed to start the routine.",
    404: "There's no routine at that address any more.",
    429: "The routine reached its hourly limit.",
}


def ring_later(context: AppContext, background: BackgroundTasks, rings: list[Ring]) -> None:
    for ring in rings:
        background.add_task(_ring, context, ring)


def ring_in_thread(context: AppContext, rings: list[Ring]) -> None:
    for ring in rings:
        Thread(target=_ring, args=(context, ring), daemon=True).start()


def announce(rings: list[Ring], otherwise: str = "") -> str:
    return f" Waking {' and '.join(ring.agent_name for ring in rings)} now." if rings else otherwise


def _ring(context: AppContext, ring: Ring) -> None:
    try:
        problem = anyio.run(_send, ring.url, vault.unseal(context.settings.secret_key, ring.sealed_key))
    except Invalid as error:
        problem = str(error)
    with context.database.transaction() as session:
        wakeups.finish(session, ring, problem)


async def _send(url: str, key: str) -> str | None:
    parts = outbound.split_url(url, wakeups.WRONG_ADDRESS)
    headers = {"Authorization": f"Bearer {key}", "anthropic-version": "2023-06-01"}
    try:
        with anyio.fail_after(TIMEOUT_SECONDS):
            address = await outbound.public_address(parts.hostname or "", UNREACHABLE)
            request = outbound.pinned(parts, address, headers)
            async with (
                outbound.client(TIMEOUT_SECONDS) as http,
                http.stream("POST", json={"text": MESSAGE}, **request) as response,
            ):
                status = response.status_code
    except (OSError, UnicodeError, httpx2.HTTPError, httpx2.InvalidURL):
        return UNREACHABLE
    return None if 200 <= status < 300 else PROBLEMS.get(status, f"It answered with error {status}.")
