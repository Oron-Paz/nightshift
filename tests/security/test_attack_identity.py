import pytest

from nightshift.services import agents

from .attacker import ACCEPT, Caller


def last_actor(history, goal):
    return history(goal.id)[-1].actor_id


@pytest.mark.parametrize("name", ["agent_id", "agent", "actor_id", "claimed_by", "created_by", "as", "client_id"])
def test_arguments_cannot_change_who_is_calling(mallory, muse, goal, history, name):
    mallory.call("add_task", goal_id=str(goal.id), title="Whose is this?", **{name: str(muse.id)})
    assert {event.actor_id for event in history(goal.id)} <= {None, mallory.id}
    assert mallory.do("get_brief").startswith("You are Mallory.")


@pytest.mark.parametrize(
    "name", ["X-Agent-Id", "X-Agent", "X-Forwarded-User", "X-Nightshift-Agent", "Mcp-Session-Id", "Mcp-Client-Id"]
)
def test_headers_cannot_change_who_is_calling(mallory, muse, goal, history, name):
    mallory.call("add_task", goal_id=str(goal.id), title="Whose is this?", headers={name: str(muse.id)})
    assert last_actor(history, goal) == mallory.id


def test_request_metadata_cannot_change_who_is_calling(mallory, muse, goal, history):
    identity = {"agent_id": str(muse.id), "clientId": str(muse.id), "subject": str(muse.id), "token": muse.token}
    mallory.call("add_task", goal_id=str(goal.id), title="Whose is this?", meta=identity)
    assert last_actor(history, goal) == mallory.id


def test_a_session_started_by_one_agent_is_useless_to_another(web, mallory, muse, goal, history):
    hello = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "Muse", "version": "1"},
        },
    }
    session_id = web.post("/mcp", json=hello, headers=muse.headers).headers.get("mcp-session-id", "none")
    reply = mallory.call("get_brief", headers={"Mcp-Session-Id": session_id})
    assert reply.response.status_code >= 400 or reply.text.startswith("You are Mallory.")
    anonymous = {**ACCEPT, "Mcp-Session-Id": session_id}
    assert web.post("/mcp", json=hello, headers=anonymous).status_code == 401


def test_two_authorization_headers_never_mix_identities(web, mallory, muse):
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "get_brief", "arguments": {}}}
    headers = [*ACCEPT.items(), ("Authorization", f"Bearer {mallory.token}"), ("Authorization", "Bearer guess")]
    response = web.post("/mcp", json=body, headers=headers)
    assert response.status_code == 401 or "You are Mallory." in response.text


def test_an_agent_cannot_finish_or_release_another_agents_task(mallory, muse, goal):
    task = muse.add_task(goal.id, "Find lodging")
    muse.do("claim_task", task_id=task)
    for outcome in ("done", "release"):
        assert mallory.call("finish_task", task_id=task, outcome=outcome, result="mine now").refused
    assert mallory.call("claim_task", task_id=task).refused
    assert "Find lodging" in muse.brief(goal.id).split("## Tasks you hold")[1].split("## ")[0]


def test_another_agents_idempotency_key_reveals_and_blocks_nothing(mallory, muse, goal, history):
    request = {"goal_id": str(goal.id), "title": "Find lodging", "idempotency_key": "shared-key"}
    original = muse.do("add_task", **request)
    copied = mallory.do("add_task", **request)
    assert copied != original
    assert last_actor(history, goal) == mallory.id

    mallory.do("post_update", goal_id=str(goal.id), text="squatting", idempotency_key="guessable-key")
    muse.do("post_update", goal_id=str(goal.id), text="real finding", idempotency_key="guessable-key")
    assert history(goal.id)[-1].payload["text"] == "real finding"


def test_a_key_cannot_be_reused_for_a_different_request(mallory, goal, history):
    mallory.do("post_update", goal_id=str(goal.id), text="one", idempotency_key="k")
    before = len(history(goal.id))
    assert mallory.call("post_update", goal_id=str(goal.id), text="two", idempotency_key="k").refused
    assert mallory.call("add_task", goal_id=str(goal.id), title="one", idempotency_key="k").refused
    assert len(history(goal.id)) == before


def ping(web, token: str) -> int:
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
    return web.post(
        "/mcp", json=body, headers={**ACCEPT, "Authorization": f"Bearer {token}".encode("latin-1")}
    ).status_code


def test_a_revoked_token_stops_working_at_once(web, database, clock, mallory, goal, history):
    assert ping(web, mallory.token) == 200
    before = len(history(goal.id))
    with database.transaction() as session:
        agents.revoke(session, mallory.id, now=clock())
    assert ping(web, mallory.token) == 401
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "get_brief", "arguments": {}}}
    assert web.post("/mcp", json=body, headers=mallory.headers).status_code == 401
    assert len(history(goal.id)) == before


def test_a_rotated_token_replaces_the_old_one(web, database, mallory, goal):
    with database.transaction() as session:
        agent, token = agents.rotate_token(session, mallory.id)
    assert ping(web, mallory.token) == 401
    assert Caller(web, agent, token).do("get_brief").startswith("You are Mallory.")


def test_guesses_and_stolen_hashes_are_not_tokens(web, mallory):
    guesses = ["", " ", "null", "ns_", mallory.token[:-1], mallory.token + "x", mallory.token.upper(), "x" * 50_000]
    guesses += [mallory.agent.token_hash, str(mallory.id), "Mallory", "\xff\xfe"]
    assert {ping(web, guess) for guess in guesses} == {401}


def test_a_token_in_the_url_or_another_scheme_is_refused(web, mallory):
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
    url = f"/mcp?token={mallory.token}&access_token={mallory.token}"
    assert web.post(url, json=body, headers=ACCEPT).status_code == 401
    for value in (mallory.token, f"Basic {mallory.token}", f"Token {mallory.token}"):
        assert web.post("/mcp", json=body, headers={**ACCEPT, "Authorization": value}).status_code == 401
