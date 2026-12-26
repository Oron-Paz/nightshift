import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from typing import Any

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from nightshift.db import Database
from nightshift.errors import NightshiftError
from nightshift.models import Event

Action = Callable[[Session], Any]
LOCK_WAITERS = text(
    "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND wait_event_type = 'Lock'"
)


@pytest.fixture
def attempt(database: Database) -> Callable[[Action], Any]:
    """Run an action in its own transaction and return its result, or the rule it broke."""

    def run(action: Action) -> Any:
        try:
            with database.transaction() as session:
                return action(session)
        except NightshiftError as error:
            return error

    return run


@pytest.fixture
def race(attempt) -> Callable[..., list[Any]]:
    """Start every action at the same moment, each in its own thread and transaction."""

    def run(*actions: Action) -> list[Any]:
        barrier = Barrier(len(actions))

        def start(action: Action) -> Any:
            barrier.wait(timeout=10)
            return attempt(action)

        with ThreadPoolExecutor(len(actions)) as pool:
            return [future.result(timeout=30) for future in [pool.submit(start, action) for action in actions]]

    return run


@pytest.fixture
def overtake(database: Database, attempt) -> Callable[[Action, Action], Any]:
    """Run second while first is still uncommitted, commit first once second is blocked, and return second's result."""

    def run(first: Action, second: Action) -> Any:
        with ThreadPoolExecutor(1) as pool:
            with database.transaction() as session:
                first(session)
                session.flush()
                blocked = pool.submit(attempt, second)
                _wait_for_lock(database)
            return blocked.result(timeout=30)

    return run


@pytest.fixture
def event_types(database: Database) -> Callable[..., list[str]]:
    def read(after: int = 0) -> list[str]:
        with database.transaction() as session:
            return list(session.scalars(select(Event.type).where(Event.id > after).order_by(Event.id)))

    return read


@pytest.fixture
def last_event(database: Database) -> Callable[[], int]:
    def read() -> int:
        with database.transaction() as session:
            return session.scalar(select(func.max(Event.id))) or 0

    return read


def _wait_for_lock(database: Database) -> None:
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        with database.transaction() as session:
            if session.scalar(LOCK_WAITERS):
                return
        time.sleep(0.01)
    raise AssertionError("The second action never waited for the first.")
