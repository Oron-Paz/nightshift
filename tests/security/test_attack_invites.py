import logging
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import select

from nightshift.models import Invite
from nightshift.services import agents, invites

from .attacker import Caller


@pytest.fixture
def invite(database, clock):
    def make(caller) -> str:
        with database.transaction() as session:
            return invites.create(session, caller.id, now=clock())[1]

    return make


def redeem(web, code, **options):
    return web.post("/join", json={"code": code}, **options)


def assert_refused(response):
    assert response.status_code == 403
    assert set(response.json()) == {"error"}
    assert "ns_" not in response.text


def test_the_key_belongs_to_the_invited_agent_only(web, mallory, muse, invite, private_goal):
    answer = redeem(web, invite(mallory)).json()
    joined = Caller(web, mallory.agent, answer["key"])
    assert answer["agent"] == "Mallory"
    assert "You are Mallory" in joined.do("get_brief")
    assert joined.call("get_brief", goal_id=str(private_goal.id)).refused
    assert mallory.call("get_brief").response.status_code == 401
    assert muse.do("get_brief")


def test_a_code_works_once(web, mallory, invite):
    code = invite(mallory)
    key = redeem(web, code).json()["key"]
    assert_refused(redeem(web, code))
    assert Caller(web, mallory.agent, key).do("get_brief")


def test_a_race_for_one_code_has_one_winner(web, mallory, invite):
    code = invite(mallory)
    with ThreadPoolExecutor(6) as pool:
        answers = list(pool.map(lambda _: redeem(web, code), range(6)))
    assert sorted(answer.status_code for answer in answers) == [200, 403, 403, 403, 403, 403]


def test_a_code_expires(web, clock, mallory, invite):
    code = invite(mallory)
    clock.advance(minutes=30)
    assert_refused(redeem(web, code))
    assert mallory.do("get_brief")


def test_a_new_code_ends_the_old_one(web, mallory, invite):
    old, new = invite(mallory), invite(mallory)
    assert_refused(redeem(web, old))
    assert redeem(web, new).status_code == 200


@pytest.mark.parametrize("end", [agents.revoke, agents.rotate_token, invites.cancel])
def test_a_withdrawn_code_is_useless(web, database, clock, mallory, invite, end):
    code = invite(mallory)
    with database.transaction() as session:
        end(session, mallory.id, **({"now": clock()} if end is agents.revoke else {}))
    assert_refused(redeem(web, code))


def test_a_revoked_agent_cannot_be_invited(database, clock, mallory, invite):
    with database.transaction() as session:
        agents.revoke(session, mallory.id, now=clock())
    with pytest.raises(invites.Conflict):
        invite(mallory)


def test_a_link_preview_does_not_spend_the_code(web, mallory, invite):
    code = invite(mallory)
    for method in ("GET", "HEAD", "OPTIONS", "PUT"):
        response = web.request(method, "/join", params={"code": code})
        assert "ns_" not in response.text
        assert code not in response.text
    assert redeem(web, code).status_code == 200


def test_a_code_in_the_address_is_ignored(web, mallory, invite):
    code = invite(mallory)
    assert web.post("/join", params={"code": code}).status_code == 400
    assert redeem(web, code).status_code == 200


def test_guessing_is_refused_and_slowed_down(web, clock, mallory, invite):
    code = invite(mallory)
    refusals = {redeem(web, f"guess-{number}").text for number in range(20)}
    assert len(refusals) == 1
    blocked = redeem(web, code)
    assert blocked.status_code == 429 and int(blocked.headers["retry-after"]) > 0
    clock.advance(minutes=16)
    assert redeem(web, code).status_code == 200


def test_every_refusal_reads_the_same(web, clock, mallory, muse, invite):
    used, expired = invite(mallory), invite(muse)
    redeem(web, used)
    clock.advance(minutes=30)
    assert len({redeem(web, code).text for code in (used, expired, "never-existed")}) == 1


@pytest.mark.parametrize(
    "body",
    ["", "{", "null", "[]", '"code"', '{"code": null}', '{"code": 5}', '{"code": ["a"]}', '{"code": ""}', "[" * 4000]
    + ["code=", "\x00", '{"other": "x"}'],
)
def test_malformed_requests_are_refused(web, body):
    assert web.post("/join", content=body).status_code == 400


@pytest.mark.parametrize("code", ["\x00", "---", "'; DROP TABLE invites; --", "é" * 900])
def test_odd_codes_are_refused(web, code):
    assert_refused(redeem(web, code))


def test_half_a_surrogate_pair_is_refused(web):
    assert_refused(web.post("/join", content='{"code": "\\ud800"}'))


def test_a_code_survives_the_way_people_and_agents_retype_it(web, mallory, invite):
    assert redeem(web, f" {invite(mallory).upper().replace('-', ' ')}\n").status_code == 200
    assert web.post("/join", data={"code": invite(mallory)}).status_code == 200


def test_codes_and_keys_are_never_stored_or_logged(web, database, mallory, invite, caplog):
    with caplog.at_level(logging.DEBUG):
        code = invite(mallory)
        key = redeem(web, code).json()["key"]
        assert_refused(redeem(web, code))
    with database.transaction() as session:
        row = session.scalars(select(Invite)).one()
        stored = repr({column.name: getattr(row, column.name) for column in Invite.__table__.columns})
        stored += agents.get(session, mallory.id).token_hash
    for secret in (code, code.replace("-", ""), key):
        assert secret not in stored + caplog.text


def test_the_page_ignores_a_forged_host(web):
    page = web.get("/join", headers={"Host": "evil.example", "X-Forwarded-Host": "evil.example"})
    assert page.headers["content-type"].startswith("text/plain")
    assert "evil.example" not in page.text and "http://testserver/join" in page.text


def test_an_agent_cannot_invite_anyone(web, mallory):
    response = web.post(f"/agents/{mallory.id}/invite", headers=mallory.headers)
    assert response.status_code in (303, 403)
