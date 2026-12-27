import re
from html import unescape

import pytest

from nightshift.models import GoalStatus
from nightshift.services import agents, goals, tasks, waits

PRICES = "Checking prices in Monterey"


@pytest.fixture
def team(make_agent, make_goal):
    (muse, token), (grok, grok_token) = make_agent("Muse"), make_agent("Grok")
    return muse, token, grok, grok_token, str(make_goal(muse, grok).id)


@pytest.fixture
def muse(connect, team):
    return connect(team[1])


@pytest.fixture
def task(database, clock, team):
    with database.transaction() as session:
        return str(tasks.add(session, team[4], "Find lodging", now=clock()).id)


def chat(owner, goal: str, path: str = "") -> str:
    return unescape(owner.get(f"/goals/{goal}{path}").text)


def test_the_card_shows_what_the_agent_says(owner, muse, team, task, clock):
    goal = team[4]
    claimed = muse.ok("claim_task", task_id=task)
    assert "show_progress" in claimed and goal in claimed
    page = "https://WWW.Booking.example/rooms?city=Monterey"
    muse.ok("show_progress", goal_id=goal, doing=PRICES, page=page, task_id=task)
    clock.advance(minutes=2)
    card = chat(owner, goal).split('id="working"')[1].split("</form>")[0]
    assert PRICES in card and "Find lodging" in card and "2 min ago" in card and "(agent)" in card
    link = 'href="https://www.booking.example/rooms?city=Monterey" target="_blank" rel="noopener noreferrer"'
    assert "<span>www.booking.example</span>" in card and link in card
    assert "is working" not in card and "Live" not in card
    assert f'Muse</bdi><span class="visually-hidden"> (agent)</span> is working: <q dir="auto">{PRICES}</q>' in (
        unescape(owner.get("/").text)
    )
    assert PRICES in chat(owner, goal, "/tasks") and PRICES in chat(owner, goal, "/live")


def test_a_refresh_keeps_the_dots_and_replaces_the_line(owner, muse, team):
    goal, shown = team[4], f"/chat/live?working={team[0].id}"
    muse.ok("show_progress", goal_id=goal, doing=PRICES)
    muse.ok("show_progress", goal_id=goal, doing="Comparing two rooms")
    update = chat(owner, goal, shown)
    assert "Comparing two rooms" in update and PRICES not in update
    assert f'id="doing-{team[0].id}" hx-swap-oob="true"' in update and 'class="dots"' not in update
    assert 'class="dots"' in chat(owner, goal, "/chat/live")


def test_it_leaves_no_history_and_wakes_nobody(owner, muse, team, connect):
    goal, grok = team[4], connect(team[3])
    grok.ok("get_brief")
    before = chat(owner, goal, "/chat/live")
    muse.ok("show_progress", goal_id=goal, doing=PRICES)
    assert PRICES not in grok.ok("get_brief") and "Nothing new." in grok.ok("get_brief")
    latest = re.compile(r"after=(\d+)")
    assert latest.findall(chat(owner, goal, "/chat/live")) == latest.findall(before)


@pytest.mark.parametrize("ending", ["finish", "release", "wait", "quiet", "pause", "revoke", "remove", "cancel"])
def test_it_goes_away(owner, muse, team, task, database, clock, ending):
    agent, *_, goal = team
    muse.ok("claim_task", task_id=task)
    muse.ok("show_progress", goal_id=goal, doing=PRICES, task_id=None if ending in ("finish", "wait") else task)
    assert PRICES in chat(owner, goal)
    if ending == "finish":
        muse.ok("finish_task", task_id=task, outcome="done", result="Cabin")
    elif ending == "release":
        muse.ok("finish_task", task_id=task, outcome="release")
    elif ending == "quiet":
        clock.advance(minutes=5)
        muse.ok("get_brief")
    else:
        with database.transaction() as session:
            if ending == "wait":
                waits.start(session, session.merge(agent), now=clock())
            elif ending == "pause":
                goals.set_status(session, goal, GoalStatus.PAUSED, now=clock())
            elif ending == "revoke":
                agents.revoke(session, agent.id, now=clock())
            elif ending == "remove":
                goals.remove_agent(session, goal, agent.id, now=clock())
            else:
                tasks.cancel(session, task, now=clock())
    for path in ("", "/tasks", "/chat/live"):
        assert PRICES not in chat(owner, goal, path)
    assert PRICES not in owner.get("/").text


def test_a_line_said_right_after_a_wait_ended_is_shown(owner, muse, team, database, clock):
    muse.ok("get_brief")
    with database.transaction() as session:
        agent = session.merge(team[0])
        waits.cancel(session, agent, waits.start(session, agent, now=clock()).id, now=clock())
    assert "is working" not in chat(owner, team[4])
    clock.advance(seconds=5)
    muse.ok("show_progress", goal_id=team[4], doing=PRICES)
    assert PRICES in chat(owner, team[4])


def test_agent_text_and_addresses_cannot_mislead(owner, muse, team):
    goal = team[4]
    muse.ok("show_progress", goal_id=goal, doing="<b>Hi</b>\n\u202eYou approved it", page="http://plain.example/x")
    page = owner.get(f"/goals/{goal}").text
    assert "&lt;b&gt;Hi&lt;/b&gt; You approved it" in page and "\u202e" not in page
    assert "plain.example" in page and "Open site" not in page
    muse.ok("show_progress", goal_id=goal, doing="Hi", page="https://bооking.example/")
    assert "xn--" in owner.get(f"/goals/{goal}").text
    for bad in (
        "javascript:alert(1)",
        "javascript://a.example/%0aalert(1)",
        "https://booking.example@evil.example/",
        "https://evil.example\\@booking.example/",
        "https://evil.example\\.booking.example/",
        "https://[::1/",
        "file:///etc/passwd",
        "about:blank",
        "https://a.example:99999/",
        'https://a.example"onclick="x/',
    ):
        text, failed = muse.call("show_progress", goal_id=goal, doing="Hi", page=bad)
        assert failed and "web address" in text, bad


def test_only_a_member_can_show_progress_and_only_on_a_task_it_holds(muse, team, task, make_goal, make_agent):
    goal = team[4]
    text, failed = muse.call("show_progress", goal_id=goal, doing="Hi", task_id=task)
    assert failed and "claim_task" in text
    elsewhere = str(make_goal(make_agent("Dots")[0]).id)
    assert muse.call("show_progress", goal_id=elsewhere, doing="Hi")[1]
    muse.ok("claim_task", task_id=task)
    other = str(make_goal(team[0]).id)
    assert "No such task" in muse.call("show_progress", goal_id=other, doing="Hi", task_id=task)[0]
    for wrong in ("  ", "x" * 121):
        assert muse.call("show_progress", goal_id=goal, doing=wrong)[1]
