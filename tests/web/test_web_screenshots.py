import re
import struct
import zlib
from base64 import b64decode

import pytest

from nightshift.screenshots import MAX_BYTES, read_picture
from nightshift.services import agents, goals, waits


def chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


def png(width: int = 8, height: int = 5, extra: bytes = b"") -> bytes:
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    pixels = zlib.compress((b"\0" + b"\x5a\x50\xd6" * 8) * 5)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + extra + chunk(b"IDAT", pixels) + chunk(b"IEND", b"")


PICTURES = {
    "png": ("image/png", png()),
    "jpeg": (
        "image/jpeg",
        b64decode(
            "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDABsSFBcUERsXFhceHBsgKEIrKCUlKFE6PTBCYFVlZF9VXVtqeJmBanGQc1tdhbWGkJ6j"
            "q62rZ4C8ybqmx5moq6T/2wBDARweHigjKE4rK06kbl1upKSkpKSkpKSkpKSkpKSkpKSkpKSkpKSkpKSkpKSkpKSkpKSkpKSkpKSk"
            "pKSkpKSkpKT/wAARCAAFAAgDASIAAhEBAxEB/8QAFQABAQAAAAAAAAAAAAAAAAAAAAT/xAAUEAEAAAAAAAAAAAAAAAAAAAAA/8QA"
            "FQEBAQAAAAAAAAAAAAAAAAAAAgX/xAAUEQEAAAAAAAAAAAAAAAAAAAAA/9oADAMBAAIRAxEAPwCYBTF//9k="
        ),
    ),
    "webp lossy": ("image/webp", b64decode("UklGRi4AAABXRUJQVlA4ICIAAABwAQCdASoIAAUABABoJaACdAFAAAD+4uC/uD9QfxBUOqAA")),
    "webp lossless": ("image/webp", b64decode("UklGRh4AAABXRUJQVlA4TBEAAAAvBwABAAdQqGrVuv+BiOh/AAA=")),
    "webp extended": (
        "image/webp",
        b64decode("UklGRkAAAABXRUJQVlA4WAoAAAAAAAAABwAABAAAVlA4ICIAAABwAQCdASoIAAUABABoJaACdAFAAAD+4uC/uD9QfxBUOqAA"),
    ),
}


@pytest.fixture
def team(make_agent, make_goal):
    muse, token = make_agent("Muse")
    return muse, token, str(make_goal(muse).id)


@pytest.fixture
def muse(connect, team):
    return connect(team[1])


def ask(muse, goal, doing="Comparing rooms") -> str:
    reply = muse.ok("show_progress", goal_id=goal, doing=doing, screenshot=True)
    found = re.search(r"curl .*--data-binary @screenshot.png http://testserver(/screenshots/[\w-]{43})$", reply)
    assert found, reply
    return found[1]


def send(muse, address, data=None):
    return muse.http.post(address, content=png() if data is None else data)


def shown(owner, goal) -> str | None:
    found = re.search(r'<img src="(/goals/[^"]+/screenshot[^"]+)"', owner.get(f"/goals/{goal}").text)
    return found and found[1]


def test_an_agent_that_does_not_ask_gets_no_address(muse, team):
    assert "/screenshots/" not in muse.ok("show_progress", goal_id=team[2], doing="Comparing rooms")


@pytest.mark.parametrize("kind", PICTURES)
def test_the_owner_sees_a_screenshot(owner, muse, team, kind):
    media_type, data = PICTURES[kind]
    assert send(muse, ask(muse, team[2]), data).status_code == 200
    page = owner.get(f"/goals/{team[2]}").text
    assert 'width="8" height="5" alt="Screenshot from Muse (agent)"' in page
    assert "Screenshot from <time" in page and "Live" not in page
    address = shown(owner, team[2])
    assert address
    picture = owner.get(address)
    assert picture.content == data
    assert picture.headers["content-type"] == media_type
    assert picture.headers["x-content-type-options"] == "nosniff"
    assert picture.headers["cache-control"] == "no-store"
    assert "default-src 'none'" in picture.headers["content-security-policy"]


def test_an_address_works_once_and_cannot_be_read(owner, muse, team, new_browser):
    address = ask(muse, team[2])
    assert muse.http.get(address).status_code == 404
    assert send(muse, address).status_code == 200
    again = send(muse, address)
    assert again.status_code == 404 and "already used" in again.text
    picture = shown(owner, team[2])
    assert picture
    outsider = new_browser(follow_redirects=False)
    assert outsider.get(picture).status_code == 303
    token = {"Authorization": f"Bearer {team[1]}"}
    assert outsider.get(picture, headers=token).status_code == 303


def test_an_address_expires_and_is_replaced_by_the_next(owner, muse, team, clock):
    first = ask(muse, team[2])
    clock.advance(seconds=1)
    second = ask(muse, team[2])
    assert send(muse, first).status_code == 404
    clock.advance(minutes=2)
    assert send(muse, second).status_code == 404
    assert send(muse, "/screenshots/" + "x" * 43).status_code == 404
    assert not shown(owner, team[2])


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"<svg xmlns='http://www.w3.org/2000/svg'><script>alert(1)</script></svg>",
        b"<html>",
        b"GIF89a" + b"\0" * 40,
        png()[:-1],
        png()[:20],
        png(0),
        png(30_000, 30_000),
        b"\xff\xd8\xff\xd9",
        b"\xff\xd8\xff\xe0\x00\x00\xff\xd9",
        PICTURES["jpeg"][1][:-2],
        PICTURES["webp lossy"][1] + b"<html>",
        b"RIFF\x04\x00\x00\x00WEBP",
        b"RIFF\x0c\x00\x00\x00WEBPVP8X\x00\x00\x00\x00",
    ],
)
def test_only_whole_pictures_are_accepted(owner, muse, team, data):
    refused = send(muse, ask(muse, team[2]), data)
    assert refused.status_code == 415 and "Carry on" in refused.text
    assert not shown(owner, team[2])
    assert "Comparing rooms" in owner.get(f"/goals/{team[2]}").text


def test_a_large_picture_is_refused_with_or_without_a_stated_length(owner, muse, team):
    large = png(extra=chunk(b"tEXt", b"x" * MAX_BYTES))
    assert read_picture(large)
    for body in (large, iter([large[:MAX_BYTES], large[MAX_BYTES:]])):
        assert send(muse, ask(muse, team[2]), body).status_code == 413
    assert not shown(owner, team[2])


@pytest.mark.parametrize("ending", ["next line", "wait", "quiet", "revoke", "remove"])
def test_a_screenshot_goes_away_with_its_line(owner, muse, team, database, clock, ending):
    goal = team[2]
    assert send(muse, ask(muse, goal)).status_code == 200
    late, old = "", shown(owner, goal)
    assert old and owner.get(old).status_code == 200
    clock.advance(seconds=1)
    if ending == "next line":
        muse.ok("show_progress", goal_id=goal, doing="Writing it up")
    else:
        late = ask(muse, goal)
        with database.transaction() as session:
            if ending == "wait":
                waits.start(session, session.merge(team[0]), now=clock())
            elif ending == "revoke":
                agents.revoke(session, team[0].id, now=clock())
            elif ending == "remove":
                goals.remove_agent(session, goal, team[0].id, now=clock())
            else:
                clock.advance(minutes=5)
    assert not shown(owner, goal)
    assert owner.get(old).status_code == 404
    if late:
        assert send(muse, late).status_code == (404 if ending == "quiet" else 409)


def test_old_pictures_leave_memory(owner, muse, team, clock):
    screenshots = owner.client.app.state.context.screenshots
    assert send(muse, ask(muse, team[2])).status_code == 200
    assert len(screenshots._latest) == 1
    clock.advance(minutes=5)
    screenshots.redeem("anything", now=clock())
    assert not screenshots._latest
