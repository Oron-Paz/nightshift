import re
from pathlib import Path

import pytest

from nightshift.services import agents, goals, updates
from nightshift.web.connecting import standing_instruction

SETUP_GUIDE = Path(__file__).parents[2] / "docs/agents/README.md"


def test_the_setup_guide_has_the_same_standing_instruction():
    assert f"```text\n{standing_instruction(4)}\n```" in SETUP_GUIDE.read_text()


def test_token_is_shown_once_and_never_cached(owner, database, clock):
    owner.post("/agents", {"name": "Muse", "kind": "Muse"})
    with database.transaction() as session:
        agent = agents.list_all(session)[0]
    assert "ns_" not in owner.get(f"/agents/{agent.id}").text
    response = owner.post(f"/agents/{agent.id}/token")
    token = re.findall(r"ns_[\w-]+", response.text)[0]
    assert response.headers["cache-control"] == "no-store"
    assert "http://testserver/mcp" in response.text
    for path in ("/agents", f"/agents/{agent.id}", f"/agents/{agent.id}/live"):
        assert "ns_" not in owner.get(path).text
    with database.transaction() as session:
        agent = agents.authenticate(session, token, now=clock())
        assert agent and agent.name == "Muse"


@pytest.mark.parametrize("kind", ["ChatGPT dots", "Claude Duet"])
def test_agents_that_sign_in_never_mention_a_token(owner, kind):
    page = owner.post("/agents", {"name": "Helper", "kind": kind}).text
    assert "OAuth" in page
    assert "ns_" not in page
    assert "token" not in page.replace("csrf_token", "").lower()


def test_showing_a_token_replaces_the_token(owner, database, clock, make_agent):
    agent, old = make_agent("Muse")
    new = re.findall(r"ns_[\w-]+", owner.post(f"/agents/{agent.id}/token").text)[0]
    with database.transaction() as session:
        assert agents.authenticate(session, old, now=clock()) is None
        assert agents.authenticate(session, new, now=clock())


def test_signing_out_ends_the_token(owner, database, clock, make_agent):
    agent, token = make_agent("Muse")
    assert "Signed out" in owner.post(f"/agents/{agent.id}/rotate").text
    with database.transaction() as session:
        assert agents.authenticate(session, token, now=clock()) is None


def test_revoking_stops_the_agent(owner, database, clock, make_agent):
    agent, token = make_agent("Muse")
    page = owner.post(f"/agents/{agent.id}/revoke").text
    assert "Muse is revoked" in page
    assert "Revoked (1)" in page
    with database.transaction() as session:
        assert agents.authenticate(session, token, now=clock()) is None
    refused = owner.post(f"/agents/{agent.id}/rotate")
    assert refused.status_code == 409
    assert "Create a new one instead" in refused.text


def test_last_seen(owner, database, clock, make_agent):
    _, token = make_agent("Muse")
    assert "Hasn't connected yet" in owner.get("/agents").text
    with database.transaction() as session:
        agents.authenticate(session, token, now=clock())
    clock.advance(hours=3)
    assert "3 h ago" in owner.get("/agents").text


def test_a_refused_agent_keeps_what_was_typed(owner, make_agent):
    make_agent("Muse")
    response = owner.post("/agents", {"name": "Muse", "kind": "Instinct"})
    assert response.status_code == 409
    assert "already exists" in response.text
    assert 'value="Muse"' in response.text
    assert re.search(r'value="Instinct" required checked', response.text)


def test_agents_say_how_many_goals_they_are_on(owner, database, clock, make_agent):
    agent, _ = make_agent("Muse")
    assert "No active goals" in owner.get("/agents").text
    with database.transaction() as session:
        goals.create(session, title="Plan a trip", definition_of_done="A plan.", agent_ids=[agent.id], now=clock())
    assert "On 1 active goal<" in owner.get("/agents").text


def test_a_revoked_agents_name_can_be_used_again(owner, database, clock, make_agent, make_goal):
    first, _ = make_agent("Muse")
    goal = make_goal(first)
    with database.transaction() as session:
        updates.post(session, first, goal.id, "Cabins cost $120.", now=clock())
    for _ in range(2):
        with database.transaction() as session:
            newest = next(agent for agent in agents.list_all(session) if agent.name == "Muse")
        owner.post(f"/agents/{newest.id}/revoke")
        assert "Connect <bdi>Muse</bdi>" in owner.post("/agents", {"name": "Muse", "kind": "Muse"}).text
    with database.transaction() as session:
        assert {agent.name: bool(agent.revoked_at) for agent in agents.list_all(session)} == {
            "Muse": False,
            "Muse (revoked)": True,
            "Muse (revoked 2)": True,
        }
    assert '<bdi class="actor">Muse (revoked)</bdi>' in owner.get(f"/goals/{goal.id}/chat").text
