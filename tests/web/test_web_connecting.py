import re
from html import unescape
from urllib.parse import parse_qs, unquote, urlsplit

import pytest
from fastapi.testclient import TestClient
from joiner import Joiner

from nightshift import brief
from nightshift.models import Wait, WaitStatus
from nightshift.services import agents, events, goals, waits
from nightshift.web.connecting import GROK_CHAT, GROK_CHAT_LIMIT, KINDS, kind_at


@pytest.fixture
def owner(browser):
    with browser.client:
        browser.log_in()
        yield browser


@pytest.fixture
def stranger(owner):
    client = TestClient(owner.client.app)

    def send(method, url, headers, body):
        response = client.request(method, url, headers=headers, content=body)
        return response.status_code, response.text

    return send


def message_on(page) -> str:
    return unescape(re.findall(r'<pre id="message-[^>]*>(.*?)</pre>', page.text, re.S)[0])


def stage(owner, agent) -> str:
    return re.findall(r"live\?shown=(\w+)", owner.get(f"/agents/{agent.id}").text)[0]


def find(database, name):
    with database.transaction() as session:
        return next(agent for agent in agents.list_all(session) if agent.name == name)


def test_one_message_is_all_an_agent_needs(owner, stranger, database, clock, make_goal):
    page = owner.post("/agents", {"kind": "Instinct"})
    instinct = find(database, "Instinct")
    first = make_goal(instinct)
    clock.advance(minutes=1)
    second = make_goal(instinct, title="Second goal")
    joiner = Joiner(message_on(page), stranger)
    assert "Plan a trip" in joiner.work()
    with database.transaction() as session:
        posted = events.timeline(session, first.id)[0]
        assert (posted.type, posted.actor_id) == ("update_posted", instinct.id)
    joiner.known["YOUR-GOAL-ID"] = str(second.id)
    reads = re.findall(r"^curl .*?'$(?=\n\n)", joiner.read_the_page(), re.M | re.S)
    assert "Second goal" in str(joiner.follow(reads[2]))


def test_an_address_never_carries_the_code(owner):
    message = message_on(owner.post("/agents", {"kind": "Instinct"}))
    code = re.findall(r'"code": "([^"]+)"', message)[0]
    assert not [url for url in re.findall(r"https?://\S+", message) if code in url]


def test_the_status_follows_the_agent(owner, database, clock):
    owner.post("/agents", {"kind": "Claude Duet"})
    claude = find(database, "Claude")
    assert stage(owner, claude) == "waiting"
    with database.transaction() as session:
        agents.mark_seen(agents.get(session, claude.id), now=clock())
    assert stage(owner, claude) == "no_goal"
    with database.transaction() as session:
        goal = goals.create(session, title="Trip", definition_of_done="A plan.", now=clock())
    page = owner.post(f"/agents/{claude.id}/goals", {"goal_id": str(goal.id)})
    assert "won't start until you tell it to" in page.text
    assert "Please start on NightShift now" in page.text
    assert "hasn't started yet" in unescape(owner.get(f"/goals/{goal.id}").text)
    assert "is connected but hasn't started" in unescape(owner.get("/").text)
    with database.transaction() as session:
        brief.build(session, agents.get(session, claude.id), goal.id, now=clock())
    assert stage(owner, claude) == "working"
    assert "hasn't started" not in owner.get(f"/goals/{goal.id}").text
    with database.transaction() as session:
        waits.start(session, agents.get(session, claude.id), now=clock())
    assert stage(owner, claude) == "listening"
    clock.advance(minutes=11)
    assert stage(owner, claude) == "quiet"


def test_the_live_status_only_answers_when_something_changed(owner, make_agent, database, clock):
    agent, _ = make_agent("Muse")
    assert owner.get(f"/agents/{agent.id}/live?shown=waiting").status_code == 204
    with database.transaction() as session:
        agents.mark_seen(agents.get(session, agent.id), now=clock())
    changed = owner.get(f"/agents/{agent.id}/live?shown=waiting")
    assert changed.status_code == 200 and "shown=no_goal" in changed.text and "<html" not in changed.text


def test_invite_stages(owner, stranger, database, clock):
    page = owner.post("/agents", {"kind": "Instinct"})
    instinct = find(database, "Instinct")
    assert stage(owner, instinct) == "invited"
    clock.advance(minutes=30)
    assert stage(owner, instinct) == "expired"
    page = owner.post(f"/agents/{instinct.id}/invite")
    joiner = Joiner(message_on(page), stranger)
    joiner.follow(re.findall(r"^curl .*?'$(?=\n\n)", joiner.read_the_page(), re.M | re.S)[0])
    assert stage(owner, instinct) == "joined"


def test_connecting_again_starts_from_the_beginning(owner, database, clock, make_agent, make_goal):
    agent, token = make_agent("Muse")
    make_goal(agent)
    with database.transaction() as session:
        agents.authenticate(session, token, now=clock())
        session.add(
            Wait(agent_id=agent.id, status=WaitStatus.WORKING, created_at=clock(), last_polled_at=clock(), reply="")
        )
    owner.post(f"/agents/{agent.id}/rotate")
    assert stage(owner, agent) == "waiting"


def test_claudes_link_fills_in_the_address(owner):
    page = unescape(owner.post("/agents", {"kind": "Claude Duet"}).text)
    link = next(link for link in re.findall(r'href="(https://claude\.ai/[^"]+)"', page) if "modal" in link)
    assert parse_qs(urlsplit(link).query) == {
        "modal": ["add-custom-connector"],
        "connectorName": ["NightShift"],
        "connectorUrl": ["http://testserver/mcp"],
    }


def test_groks_links_fit_and_hold_no_secret(owner, database, clock, make_goal):
    links = re.findall(rf'href="{re.escape(GROK_CHAT)}([^"]+)"', owner.post("/agents", {"kind": "Grok Bot"}).text)
    grok = find(database, "Grok")
    make_goal(grok)
    with database.transaction() as session:
        agents.mark_seen(agents.get(session, grok.id), now=clock())
    links += re.findall(rf'href="{re.escape(GROK_CHAT)}([^"]+)"', owner.get(f"/agents/{grok.id}").text)
    messages = {unquote(link) for link in links}
    assert any("http://testserver/mcp" in message for message in messages)
    assert any("Please start" in message for message in messages)
    assert all(len(message) <= GROK_CHAT_LIMIT and "ns_" not in message for message in messages)


@pytest.mark.parametrize("kind", KINDS, ids=lambda kind: kind.name)
def test_every_kind_gets_steps_or_a_message(owner, kind):
    page = owner.post("/agents", {"kind": kind.name, "name": "Mine"})
    assert ("Connect it</h2>" in page.text) == bool(kind.steps)
    assert ("Paste this into" in page.text) != bool(kind.steps)
    assert not re.search(r"\{(address|encoded|encoded_message)\}", page.text)


def test_a_second_agent_of_a_kind_gets_its_own_name(owner, database):
    owner.post("/agents", {"kind": "Muse"})
    owner.post("/agents", {"kind": "Muse"})
    assert find(database, "Muse") and find(database, "Muse 2")
    assert "Name can't be empty" in unescape(owner.post("/agents", {"kind": "Other"}).text)


@pytest.mark.parametrize(
    ("host", "name"),
    [
        ("claude.ai", "Claude Duet"),
        ("chatgpt.com", "ChatGPT dots"),
        ("claude.ai.evil.example", "Other"),
        ("notclaude.ai", "Other"),
        ("", "Other"),
    ],
)
def test_the_kind_comes_from_the_address_that_gets_access(host, name):
    assert kind_at(host).name == name


def test_from_nothing_to_a_working_agent(owner, stranger, database):
    assert 'href="/agents">Connect an agent' in owner.get("/").text
    message = message_on(owner.post("/agents", {"kind": "Instinct"}))
    instinct = find(database, "Instinct")
    assert "Finish connecting" in owner.get("/").text
    assert re.search(rf'value="{instinct.id}" checked', owner.get("/goals/new").text)
    created = owner.post("/goals", {"title": "Trip", "definition_of_done": "A plan.", "agent_ids": str(instinct.id)})
    assert created.url.path == f"/agents/{instinct.id}"
    Joiner(message, stranger).work()
    assert stage(owner, instinct) == "working"
