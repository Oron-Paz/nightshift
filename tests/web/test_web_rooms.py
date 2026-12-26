import html
import re

import pytest

from nightshift.models import DecisionPolicy
from nightshift.services import approvals, notes, tasks, updates


def text_of(page: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", page)).split())


def event_ids(page: str) -> list[int]:
    return [int(found) for found in re.findall(r'id="event-(\d+)"', page)]


@pytest.fixture
def muse(make_agent):
    return make_agent("Muse")[0]


@pytest.fixture
def post(database, clock, muse):
    def make(goal, *texts: str) -> None:
        with database.transaction() as session:
            for text in texts:
                updates.post(session, muse, goal.id, text, now=clock())

    return make


def test_empty_rooms_say_what_happens_next(owner, make_goal):
    assert "Create a goal" in owner.get("/rooms").text
    page = owner.get(f"/goals/{make_goal().id}/room").text
    assert "No agents are on this goal yet." in text_of(page)


def test_room_reads_like_a_chat(owner, database, clock, make_goal, muse):
    goal = make_goal(muse)
    with database.transaction() as session:
        task = tasks.add(session, goal.id, "Find lodging", agent=muse, now=clock())
        tasks.claim(session, muse, task.id, now=clock())
        clock.advance(days=1)
        tasks.finish(session, muse, task.id, "done", "Hostel, $52.", now=clock())
        approvals.ask_owner(session, muse, goal.id, "Which week?", now=clock())
    page = owner.get(f"/goals/{goal.id}/room").text
    assert event_ids(page) == sorted(event_ids(page))
    assert re.findall(r'<li class="day">([^<]+)<', page) == ["Monday 5 January", "Tuesday 6 January"]
    assert re.search(r'class="routine by-[a-z]+"><span><bdi>Muse</bdi>.*started <q dir="auto">Find lodging</q>', page)
    results = [part for part in page.split("<li ") if "bubble from-agent" in part]
    assert "Muse (agent)" in text_of(results[0])
    assert "finished Find lodging Hostel, $52." in text_of(results[0])
    assert "asked you Which week?" in text_of(results[1])


def test_owner_posts_to_the_room(owner, make_goal, muse):
    goal = make_goal(muse)
    page = owner.post(f"/goals/{goal.id}/room", {"text": "Two nights only.\r\nThanks."})
    assert page.url.path == f"/goals/{goal.id}/room"
    bubble = next(part for part in page.text.split("<li ") if "bubble from-owner" in part)
    assert "Two nights only.\nThanks.</p>" in bubble
    assert "Agents read this at their next check-in, not right away." in page.text


def test_a_refused_message_keeps_what_was_typed(owner, make_goal):
    goal = make_goal()
    response = owner.post(f"/goals/{goal.id}/room", {"text": "z" * 3001})
    assert response.status_code == 422
    assert "z" * 3001 in response.text
    assert "The limit is 3000" in response.text


@pytest.mark.parametrize(("status", "said"), [("paused", "until you resume it"), ("done", "unless you reopen it")])
def test_composer_says_when_agents_will_not_act(owner, make_goal, muse, status, said):
    goal = make_goal(muse)
    owner.post(f"/goals/{goal.id}/status", {"status": status})
    assert said in text_of(owner.get(f"/goals/{goal.id}/room").text)


def test_load_earlier_reaches_every_event_once(owner, make_goal, muse, post):
    goal = make_goal(muse)
    post(goal, *(f"Update {number}." for number in range(120)))
    seen, path = [], f"/goals/{goal.id}/room"
    while path:
        page = owner.get(path).text
        seen = event_ids(page) + seen
        earlier = re.search(r'id="earlier"><a [^>]*href="([^"]+)"', page)
        path = earlier[1] if earlier else ""
    assert seen == list(range(1, 123))


def test_refresh_sends_only_newer_messages_without_gaps(owner, make_goal, muse, post):
    goal = make_goal(muse)
    page = owner.get(f"/goals/{goal.id}/room").text
    poll = re.search(r'hx-get="(/goals/[^"]+/room/live\?after=\d+)"', page)
    assert poll
    post(goal, *(f"Update {number}." for number in range(130)))
    live = owner.get(poll[1]).text
    assert event_ids(live) == list(range(3, 133))
    assert 'hx-swap-oob="beforeend:#messages"' in live
    assert f"/goals/{goal.id}/room/live?after=132" in live
    assert 'id="message"' not in live
    assert event_ids(owner.get(f"/goals/{goal.id}/room/live?after=132").text) == []


def test_one_feed_covers_every_goal(owner, make_goal, muse, post):
    lake, city = make_goal(muse, title="Lake trip"), make_goal(muse, title="City trip")
    post(lake, "Cabins are full.")
    post(city, "Trains are cheap.")
    page = owner.get("/rooms").text
    text = text_of(page)
    assert text.index("Cabins are full.") < text.index("Trains are cheap.")
    assert re.search(
        rf'href="/goals/{lake.id}/room" dir="auto"><span class="visually-hidden">in </span>Lake trip</a>', page
    )
    assert 'id="message"' not in page
    assert "Trains are cheap." not in owner.get(f"/goals/{lake.id}/room").text.split('role="log"')[1]


def test_the_shared_feed_rereads_events_that_were_saved_late(owner, make_goal, muse, post):
    post(make_goal(muse), "Saved late.")
    assert "Saved late." in owner.get("/rooms/live?after=3").text


def test_room_list_shows_what_is_waiting(owner, database, clock, make_goal, muse):
    quiet, busy = make_goal(muse, title="Quiet"), make_goal(muse, title="Busy")
    clock.advance(hours=2)
    with database.transaction() as session:
        approvals.ask_owner(session, muse, busy.id, "Which week?", now=clock())
    links = text_of(owner.get(f"/goals/{quiet.id}/room").text.split('id="room-links"')[1].split("</ul>")[0])
    assert (
        "Busy 1 waiting for you Muse (agent) asked you Which week? just now Quiet You added Muse to the goal 2 h ago"
        in links
    )


def test_details_show_who_is_working_and_what_is_written_down(owner, database, clock, make_goal, muse):
    goal = make_goal(muse)
    with database.transaction() as session:
        task = tasks.add(session, goal.id, "Find lodging", now=clock())
        tasks.claim(session, muse, task.id, now=clock())
        notes.remember(session, muse, goal.id, "Prices", "Cabins cost $120.", now=clock())
    details = text_of(owner.get(f"/goals/{goal.id}/room").text.split('id="context"')[1])
    assert "Muse hasn't connected yet Working on Find lodging" in details
    assert "Prices memory, just now" in details


def test_a_request_can_be_answered_in_the_room(owner, database, clock, make_goal, muse):
    goal = make_goal(muse)
    with database.transaction() as session:
        approval = approvals.ask_owner(session, muse, goal.id, "Which week?", ["First"], now=clock())
    refused = owner.post(f"/approvals/{approval.id}/answer", {"typed": "y" * 501, "back": "room"})
    assert refused.status_code == 422
    assert "y" * 501 in refused.text
    assert 'class="room' in refused.text
    sent = owner.post(f"/approvals/{approval.id}/answer", {"choice": "First", "back": "room"}, follow_redirects=False)
    assert sent.headers["location"] == f"/goals/{goal.id}/room#chat"


def test_automatic_approvals_are_not_shown_as_someone_talking(owner, database, clock, make_goal, muse):
    goal = make_goal(muse, decision_policy=DecisionPolicy.AUTO)
    with database.transaction() as session:
        approvals.propose_decision(session, muse, goal.id, "Take the bus", "Cheap.", now=clock())
    page = owner.get(f"/goals/{goal.id}/room").text
    assert re.search(r'class="routine"><span><bdi>Nightshift</bdi>\s*approved', page)


def test_requests_say_whether_they_still_need_the_owner(owner, database, clock, make_goal, muse):
    goal = make_goal(muse)
    with database.transaction() as session:
        question = approvals.ask_owner(session, muse, goal.id, "Which week?", now=clock())
        clock.advance(minutes=1)
        approvals.propose_decision(session, muse, goal.id, "Take the bus", "Cheap.", now=clock())
        decision = approvals.list_pending(session, goal.id)[1]
    room = f"/goals/{goal.id}/room"
    page = owner.get(room).text
    assert text_of(page.split('role="log"')[1].split("</ol>")[0]).count("Waiting for you") == 2
    assert f'href="#request-{question.id}">Answer</a>' in page
    assert f'href="{room}#request-{decision.id}">Review</a>' in owner.get("/rooms").text
    with database.transaction() as session:
        approvals.answer_question(session, question.id, "The first", now=clock())
        approvals.resolve_decision(session, decision.id, approve=False, now=clock())
    for path in (room, "/rooms"):
        assert "Waiting for you" not in text_of(owner.get(path).text)
        live = owner.get(f"{path}/live?after=4").text
        states = re.findall(r'<p class="request-state" id="state-([^"]+)" hx-swap-oob="true">(.*?)</p>', live, re.S)
        assert [(id, text_of(state)) for id, state in states] == [
            (str(question.id), "Answered"),
            (str(decision.decision_id), "Rejected"),
        ]


def test_minor_events_fold_and_nearby_messages_group(owner, database, clock, make_goal, muse, post):
    goal = make_goal(muse)
    with database.transaction() as session:
        for title in ("Bus", "Train", "Car"):
            tasks.add(session, goal.id, title, agent=muse, now=clock())
    post(goal, "One.", "Two.")
    clock.advance(minutes=20)
    post(goal, "Three.")
    page = owner.get(f"/goals/{goal.id}/room").text
    assert event_ids(page) == list(range(1, 9))
    folded, shown = page.split("<details>")[1].split("</details>")
    assert "4 more changes by you and Muse" in text_of(folded)
    assert "Bus" in folded and "Train" in folded and "Car" not in folded
    assert "Car" in shown
    assert re.findall(r'id="event-(\d+)"[^>]*class="bubble from-agent continues"', page) == ["7"]
    live = owner.get(f"/goals/{goal.id}/room/live?after=6").text
    assert re.findall(r'id="event-(\d+)"[^>]*class="bubble from-agent continues"', live) == ["7"]


def test_lists_in_messages_are_lists(owner, make_goal, muse, post):
    goal = make_goal(muse)
    post(goal, "Found:\n\n2. Hostel <b>\n   $52\n3) Motel\n- One bed\n\nMore soon.")
    page = owner.get(f"/goals/{goal.id}/room").text
    assert '<li value="2" dir="auto">Hostel &lt;b&gt;\n$52</li><li value="3" dir="auto">Motel</li></ol>' in page
    assert '<ul><li dir="auto">One bed</li></ul>' in page
    assert '<p dir="auto">More soon.</p>' in page
