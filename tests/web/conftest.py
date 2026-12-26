import re
from collections.abc import Callable, Iterator

import pytest
from fastapi.testclient import TestClient
from httpx2 import Response

from nightshift.app import create_app
from nightshift.config import Settings
from nightshift.db import Database


class Browser:
    """Submits forms the way the pages do, with the CSRF token from the last page seen."""

    def __init__(self, client: TestClient) -> None:
        self.client = client
        self.token = ""

    def get(self, url: str, **kwargs) -> Response:
        response = self.client.get(url, **kwargs)
        if found := re.search(r'name="csrf_token" value="([^"]+)"', response.text):
            self.token = found[1]
        return response

    def post(self, url: str, data: dict | None = None, **kwargs) -> Response:
        return self.client.post(url, data={"csrf_token": self.token, **(data or {})}, **kwargs)

    def log_in(self, password: str = "correct horse battery", next: str = "/", **kwargs) -> Response:
        self.get("/login")
        response = self.post("/login", {"password": password, "next": next}, **kwargs)
        if response.is_success or response.is_redirect:
            self.get("/")
        return response


@pytest.fixture
def new_browser(settings: Settings, database: Database, clock) -> Iterator[Callable[..., Browser]]:
    clients: list[TestClient] = []
    app = create_app(settings, clock=clock)

    def make(**kwargs) -> Browser:
        client = TestClient(app, **kwargs)
        clients.append(client)
        return Browser(client)

    yield make
    for client in clients:
        client.close()
    app.state.context.database.dispose()


@pytest.fixture
def browser(new_browser) -> Browser:
    return new_browser()


@pytest.fixture
def owner(browser: Browser) -> Browser:
    browser.log_in()
    return browser
