import os
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from pydantic import SecretStr
from sqlalchemy import make_url, text

from nightshift import migrate
from nightshift.config import Settings
from nightshift.db import Database
from nightshift.models import Agent, Base, Goal
from nightshift.services import agents, goals

SERVER_URL = os.environ.get(
    "NIGHTSHIFT_TEST_DATABASE_URL", "postgresql+psycopg://nightshift:nightshift@127.0.0.1:54329/nightshift"
)
OWNER_PASSWORD = "correct horse battery"
START = datetime(2026, 1, 5, 9, 0, tzinfo=UTC)


class FakeClock:
    def __init__(self) -> None:
        self.current = START

    def __call__(self) -> datetime:
        return self.current

    def advance(self, **delta: float) -> datetime:
        self.current += timedelta(**delta)
        return self.current


@pytest.fixture(scope="session")
def database_url() -> Iterator[str]:
    server = make_url(SERVER_URL)
    name = f"nightshift_test_{uuid4().hex}"
    admin = server.set(drivername="postgresql").render_as_string(hide_password=False)
    with psycopg.connect(admin, autocommit=True) as connection:
        connection.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    url = server.set(database=name).render_as_string(hide_password=False)
    migrate.upgrade(url)
    yield url
    with psycopg.connect(admin, autocommit=True) as connection:
        connection.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


@pytest.fixture(scope="session")
def shared_database(database_url: str) -> Iterator[Database]:
    database = Database(database_url)
    yield database
    database.dispose()


@pytest.fixture
def database(shared_database: Database) -> Database:
    tables = ", ".join(table.name for table in Base.metadata.sorted_tables)
    with shared_database.transaction() as session:
        session.execute(text("ALTER TABLE events DISABLE TRIGGER events_append_only"))
        session.execute(text(f"TRUNCATE {tables} RESTART IDENTITY"))
        session.execute(text("ALTER TABLE events ENABLE TRIGGER events_append_only"))
    return shared_database


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def settings(database_url: str) -> Settings:
    return Settings(
        _env_file=None,  # pyright: ignore[reportCallIssue]
        database_url=database_url,
        public_url="http://testserver",
        owner_password=SecretStr(OWNER_PASSWORD),
        secret_key=SecretStr("s" * 32),
        rate_limit_per_minute=10_000,
    )


@pytest.fixture
def make_agent(database: Database, clock: FakeClock) -> Callable[[str], tuple[Agent, str]]:
    def make(name: str) -> tuple[Agent, str]:
        with database.transaction() as session:
            return agents.create(session, name, "test", now=clock())

    return make


@pytest.fixture
def make_goal(database: Database, clock: FakeClock) -> Callable[..., Goal]:
    def make(*members: Agent, title: str = "Plan a trip", **values: object) -> Goal:
        with database.transaction() as session:
            return goals.create(
                session,
                title=title,
                definition_of_done="A day-by-day plan with prices.",
                constraints="Under $400.",
                agent_ids=[agent.id for agent in members],
                now=clock(),
                **values,  # pyright: ignore[reportArgumentType]
            )

    return make
