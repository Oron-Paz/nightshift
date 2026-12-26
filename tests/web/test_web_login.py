import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from nightshift.app import create_app
from nightshift.web.auth import safe_next


def test_login_leads_to_the_page_asked_for(browser):
    refused = browser.get("/inbox?x=1", follow_redirects=False)
    assert refused.status_code == 303
    assert refused.headers["location"] == "/login?next=%2Finbox%3Fx%3D1"
    response = browser.log_in(next="/inbox?x=1", follow_redirects=False)
    assert (response.status_code, response.headers["location"]) == (303, "/inbox?x=1")
    assert "Nothing is waiting for you" in browser.get("/inbox").text


def test_logout_ends_the_session(owner):
    assert owner.post("/logout", follow_redirects=False).status_code == 303
    assert owner.get("/", follow_redirects=False).status_code == 303


def test_wrong_password_is_refused(browser):
    response = browser.log_in(password="wrong")
    assert response.status_code == 401
    assert "That password isn&#39;t right." in response.text


def test_too_many_attempts_are_refused_even_with_the_right_password(new_browser, clock):
    browser = new_browser()
    for _ in range(5):
        assert browser.log_in(password="wrong").status_code == 401
    refused = browser.log_in()
    assert refused.status_code == 429
    assert refused.headers["retry-after"] == "900"
    assert new_browser(client=("192.0.2.7", 1)).log_in(follow_redirects=False).status_code == 303
    clock.advance(minutes=16)
    assert browser.log_in(follow_redirects=False).status_code == 303


def test_ipv6_neighbours_share_a_limit(new_browser):
    for host in range(5):
        assert new_browser(client=(f"2001:db8::{host + 1}", 1)).log_in(password="wrong").status_code == 401
    assert new_browser(client=("2001:db8::ffff", 1)).log_in().status_code == 429


@pytest.mark.parametrize(
    "target",
    [
        "https://evil.example",
        "//evil.example",
        "/\\evil.example",
        "/\t/evil.example",
        "\\\\evil.example",
        "javascript:alert(1)",
        "evil",
        "",
    ],
)
def test_login_never_redirects_to_another_site(browser, target):
    assert safe_next(target) == "/"
    assert browser.log_in(next=target, follow_redirects=False).headers["location"] == "/"
    logged_in = browser.client.get("/login", params={"next": target}, follow_redirects=False)
    assert logged_in.headers["location"] == "/"


def test_changing_the_password_ends_old_sessions(owner, settings, database):
    changed = settings.model_copy(update={"owner_password": SecretStr("another long password")})
    app = create_app(changed)
    with TestClient(app, cookies=dict(owner.client.cookies)) as client:
        assert client.get("/", follow_redirects=False).status_code == 303


def test_a_background_refresh_after_the_session_ends_sends_the_whole_page_to_login(browser):
    headers = {"HX-Request": "true", "HX-Current-URL": "http://testserver/inbox"}
    response = browser.get("/inbox/live", headers=headers)
    assert response.headers["hx-redirect"] == "/login?next=%2Finbox"
