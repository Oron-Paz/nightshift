import pytest

from nightshift.models import EventType
from nightshift.services import approvals, events, mentions, waits


@pytest.fixture
def team(make_agent, make_goal, connect):
    (muse, muse_token), (grok, grok_token), (muse2, _) = make_agent("Muse"), make_agent("Grok"), make_agent("Muse 2")
    goal = make_goal(muse, grok, muse2)
    return muse, connect(muse_token), grok, connect(grok_token), muse2, goal


def test_names_are_found_whole_and_only_among_members(database, team, make_agent):
    muse, _, grok, _, muse2, goal = team
    make_agent("Dots")
    with database.transaction() as session:

        def to(text, by=None):
            return mentions.find(session, goal.id, text, by=by)

        assert to("@muse 2, then @Grok. @grok?") == [muse2.id, grok.id]
        assert to("(@Muse) look") == [muse.id]
        assert to("@Muses me@Muse.com @@Muse @Dots Muse") == []
        assert to("@Muse and @Grok", by=muse) == [grok.id]


def test_only_the_named_agent_hears_it(owner, database, clock, team):
    muse, as_muse, grok, as_grok, _, goal = team
    for agent in (as_muse, as_grok):
        agent.ok("get_brief", goal_id=str(goal.id))
    with database.transaction() as session:
        listening = [waits.start(session, session.merge(agent), now=clock()).id for agent in (muse, grok)]
        for agent, wait in zip((muse, grok), listening, strict=True):
            assert waits.poll(session, agent, wait, now=clock()).status == "working"
    owner.get(f"/goals/{goal.id}")
    owner.post(f"/goals/{goal.id}/chat", {"text": "@Grok is the inn still free?"})
    with database.transaction() as session:
        assert waits.poll(session, muse, listening[0], now=clock()).status == "working"
        assert waits.poll(session, grok, listening[1], now=clock()).status == "completed"
    assert "(agent)" not in owner.get(f"/goals/{goal.id}").text.split("to <bdi>Grok</bdi>")[0].rsplit("byline", 1)[1]


def test_the_brief_says_who_a_message_is_for(owner, team):
    _, muse, _, grok, _, goal = team
    grok.ok("get_brief", goal_id=str(goal.id))
    muse.ok("get_brief", goal_id=str(goal.id))
    owner.get(f"/goals/{goal.id}")
    owner.post(f"/goals/{goal.id}/chat", {"text": "@Grok is the inn still free?"})
    assert "posted to you:" in grok.ok("get_brief", goal_id=str(goal.id))
    assert "posted to Grok:" in muse.ok("get_brief", goal_id=str(goal.id))


def test_the_second_disagreement_goes_to_the_owner(owner, database, clock, team):
    _, muse, grok_agent, grok, _, goal = team
    grok.ok("post_update", goal_id=str(goal.id), text="The bus is cheaper.", disagrees=True)
    page = owner.get(f"/goals/{goal.id}").text
    assert "(agent) disagrees" in page
    refusal, failed = muse.call("post_update", goal_id=str(goal.id), text="No, the train is.", disagrees=True)
    assert failed and "ask_owner" in refusal
    assert "No, the train is." not in owner.get(f"/goals/{goal.id}").text
    muse.ok("ask_owner", goal_id=str(goal.id), question="Bus or train?", options=["Bus", "Train"])
    muse.ok("post_update", goal_id=str(goal.id), text="Meanwhile I checked hostels.")
    with database.transaction() as session:
        approvals.answer_question(session, approvals.list_pending(session, goal.id)[0].id, "Bus", now=clock())
    muse.ok("post_update", goal_id=str(goal.id), text="The Friday bus is full.", disagrees=True)


def test_a_secret_never_reaches_the_chat(owner, database, team):
    _, muse, *_, goal = team
    key = "sk-ant-api03-" + "a1B2" * 10
    muse.ok("post_update", goal_id=str(goal.id), text=f"Log in with {key} please.")
    with database.transaction() as session:
        posted = events.timeline(session, goal.id, limit=1)[0]
        assert posted.type == EventType.UPDATE_POSTED
        assert posted.payload["text"] == "Log in with [secret hidden by NightShift] please."
    assert key not in owner.get(f"/goals/{goal.id}").text


def test_the_chat_offers_the_agents_by_name(owner, team):
    page = owner.get(f"/goals/{team[5].id}").text
    assert page.count('role="option"') == 3 and 'data-name="Muse 2"' in page
