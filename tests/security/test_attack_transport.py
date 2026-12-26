import json

import pytest

INTERNALS = ("Traceback", "sqlalchemy", "psycopg", 'File "', "SELECT ", "postgresql")
MEGABYTE = 1024 * 1024
PARSE_ERROR = -32700


def post(web, caller, content, **headers):
    return web.post("/mcp", content=content, headers={**caller.headers, "Content-Type": "application/json", **headers})


def assert_refused_politely(web, caller, response):
    assert 400 <= response.status_code < 500 or response.json().get("error") or response.json()["result"]["isError"]
    assert response.status_code < 500
    assert not [word for word in INTERNALS if word in response.text]
    assert caller.do("get_brief")


def call_body(**arguments) -> str:
    params = {"name": "post_update", "arguments": arguments}
    return json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": params})


def test_a_huge_body_is_refused(web, mallory, goal):
    body = call_body(goal_id=str(goal.id), text="x" * 5 * MEGABYTE)
    response = post(web, mallory, body)
    assert response.status_code == 413
    assert_refused_politely(web, mallory, response)


def test_a_huge_body_without_a_declared_length_is_refused(web, mallory):
    def endless():
        for _ in range(16):
            yield b"x" * MEGABYTE

    assert post(web, mallory, endless()).status_code == 413
    assert mallory.do("get_brief")


@pytest.mark.parametrize(
    "body",
    [
        "",
        "{",
        "null",
        "[]",
        "[1, 2]",
        '"text"',
        "\x00\x01",
        '{"jsonrpc": "2.0"}',
        '{"jsonrpc": "1.0", "id": 1, "method": "tools/call"}',
        '{"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": []}',
        '{"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": 5}}',
        '{"jsonrpc": "2.0", "id": 1, "method": "../../admin", "params": {}}',
        "[" * 100_000 + "]" * 100_000,
        '{"a":' * 50_000 + "1" + "}" * 50_000,
    ],
    ids=range(14),
)
def test_malformed_bodies_are_refused(web, mallory, body):
    assert_refused_politely(web, mallory, post(web, mallory, body))


@pytest.mark.parametrize("value", [None, 5, True, [], {}, {"$ne": ""}, ["a"], "", " ", "\x00", "x" * 3001])
def test_malformed_text_is_refused(web, mallory, goal, history, value):
    before = len(history(goal.id))
    assert_refused_politely(web, mallory, post(web, mallory, call_body(goal_id=str(goal.id), text=value)))
    assert len(history(goal.id)) == before


@pytest.mark.parametrize("value", ["", "x", "'; DROP TABLE goals; --", "0" * 36, "\ud800", "\x00", 5, "%00", "../"])
def test_malformed_ids_are_refused(web, mallory, goal, value):
    assert_refused_politely(web, mallory, post(web, mallory, call_body(goal_id=value, text="hello")))


@pytest.mark.parametrize("value", ["x", "'; DROP TABLE tasks; --", "0" * 36, "\x00", 5, [], "../"])
def test_malformed_task_ids_are_refused_when_reading(web, mallory, goal, value):
    reply = mallory.call("get_brief", task_id=value)
    assert reply.refused
    assert_refused_politely(web, mallory, reply.response)


@pytest.mark.parametrize("key", ["", " ", "\x00", "x" * 101])
def test_malformed_idempotency_keys_are_refused(web, mallory, goal, key):
    body = call_body(goal_id=str(goal.id), text="hello", idempotency_key=key)
    assert_refused_politely(web, mallory, post(web, mallory, body))


@pytest.mark.parametrize("text", ["nul \x00 byte", "\U0001f600", "\uffff"])
def test_odd_characters_do_not_break_the_server(web, mallory, muse, goal, text):
    body = call_body(goal_id=str(goal.id), text=text, idempotency_key=text)
    response = post(web, mallory, body)
    assert response.status_code == 200
    assert not response.json()["result"].get("isError")
    assert "Mallory posted" in muse.brief(goal.id)


def test_half_a_surrogate_pair_is_rejected_as_invalid_json(web, mallory, goal):
    response = post(web, mallory, call_body(goal_id=str(goal.id), text="half \ud800 a pair"))
    assert response.status_code == 400
    assert response.json()["error"]["code"] == PARSE_ERROR
    assert_refused_politely(web, mallory, response)


@pytest.mark.parametrize("method", ["GET", "PUT", "PATCH", "DELETE"])
def test_other_methods_do_nothing(web, mallory, goal, history, method):
    before = len(history(goal.id))
    response = web.request(method, "/mcp", headers=mallory.headers)
    assert 400 <= response.status_code < 500
    assert len(history(goal.id)) == before


@pytest.mark.parametrize(
    "host", ["evil.example", "testserver.evil.example", "testserver@evil.example", "evil.example:80"]
)
def test_a_forged_host_is_refused(web, mallory, host):
    assert mallory.call("get_brief", headers={"Host": host}).response.status_code == 421


@pytest.mark.parametrize("origin", ["https://evil.example", "http://testserver.evil.example", "null", "file://"])
def test_a_forged_origin_is_refused(web, mallory, origin):
    assert mallory.call("get_brief", headers={"Origin": origin}).response.status_code == 403
