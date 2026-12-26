from collections.abc import Callable, Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from nightshift.app import create_app
from nightshift.models import Event

from .attacker import Caller


@pytest.fixture
def web(settings, database, clock) -> Iterator[TestClient]:
    app = create_app(settings, clock=clock)
    with TestClient(app, follow_redirects=False, raise_server_exceptions=False) as client:
        yield client


@pytest.fixture
def connect(web, make_agent) -> Callable[[str], Caller]:
    def make(name: str) -> Caller:
        return Caller(web, *make_agent(name))

    return make


@pytest.fixture
def mallory(connect) -> Caller:
    return connect("Mallory")


@pytest.fixture
def muse(connect) -> Caller:
    return connect("Muse")


@pytest.fixture
def goal(make_goal, mallory, muse):
    return make_goal(mallory.agent, muse.agent, title="Shared goal")


@pytest.fixture
def private_goal(make_goal, muse):
    return make_goal(muse.agent, title="Private goal")


@pytest.fixture
def history(database) -> Callable[..., list[Event]]:
    def read(goal_id: object) -> list[Event]:
        with database.transaction() as session:
            return list(session.scalars(select(Event).where(Event.goal_id == goal_id).order_by(Event.id)))

    return read
