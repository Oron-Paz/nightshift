import html
import json
import re
from urllib.parse import quote

import pytest

from nightshift.models import DecisionPolicy, GoalAgent
from nightshift.services import agents, approvals, events, tasks, updates, waits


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


def test_an_empty_chat_says_what_happens_next(owner, make_goal):
    page = owner.get(f"/goals/{make_goal().id}/chat").text
    assert "No agents are on this goal yet." in text_of(page)


def test_chat_reads_like_a_chat(owner, database, clock, make_goal, muse):
    goal = make_goal(muse)
    with database.transaction() as session:
        task = tasks.add(session, goal.id, "Find lodging", agent=muse, now=clock())
        tasks.claim(session, muse, task.id, now=clock())
        clock.advance(days=1)
        tasks.finish(session, muse, task.id, "done", "Hostel, $52.", now=clock())
        approvals.ask_owner(session, muse, goal.id, "Which week?", now=clock())
    page = owner.get(f"/goals/{goal.id}/chat").text
    assert event_ids(page) == sorted(event_ids(page))
    assert re.findall(r'<li class="day">([^<]+)<', page) == ["Monday 5 January", "Tuesday 6 January"]
    assert re.search(r'class="routine by-[a-z]+"><span><bdi>Muse</bdi>.*started <q dir="auto">Find lodging</q>', page)
    results = [part for part in page.split("<li ") if "bubble from-agent" in part]
    assert "Muse (agent)" in text_of(results[0])
    assert "finished Find lodging Hostel, $52." in text_of(results[0])
    assert "Which week?" in text_of(results[1])


def test_owner_posts_to_the_chat(owner, make_goal, muse):
    goal = make_goal(muse)
    page = owner.post(f"/goals/{goal.id}/chat", {"text": "Two nights only.\r\nThanks."})
    assert page.url.path == f"/goals/{goal.id}/chat"
    bubble = next(part for part in page.text.split("<li ") if "bubble from-owner" in part)
    assert "Two nights only.\nThanks.</p>" in bubble
    assert "next check-in" not in page.text


def test_the_page_can_send_without_reloading(owner, make_goal):
    chat = f"/goals/{make_goal().id}/chat"
    owner.get(chat)
    sent = owner.post(chat, {"text": "Any other ideas?"}, headers={"Accept": "application/json"})
    assert f'id="event-{sent.json()["id"]}"' in owner.get(f"{chat}/live").text
    assert owner.post(chat, {"text": " "}, headers={"Accept": "application/json"}).status_code == 422


def test_a_refused_message_keeps_what_was_typed(owner, make_goal):
    goal = make_goal()
    response = owner.post(f"/goals/{goal.id}/chat", {"text": "z" * 3001})
    assert response.status_code == 422
    assert "z" * 3001 in response.text
    assert "The limit is 3000" in response.text


@pytest.mark.parametrize(("status", "said"), [("paused", "until you resume it"), ("done", "unless you reopen it")])
def test_composer_says_when_agents_will_not_act(owner, make_goal, muse, status, said):
    goal = make_goal(muse)
    owner.post(f"/goals/{goal.id}/status", {"status": status})
    assert said in text_of(owner.get(f"/goals/{goal.id}/chat").text)


def test_load_earlier_reaches_every_event_once(owner, make_goal, muse, post):
    goal = make_goal(muse)
    post(goal, *(f"Update {number}." for number in range(120)))
    seen, path = [], f"/goals/{goal.id}/chat"
    while path:
        page = owner.get(path).text
        seen = event_ids(page) + seen
        earlier = re.search(r'id="earlier"><a [^>]*href="([^"]+)"', page)
        path = earlier[1] if earlier else ""
    assert seen == list(range(1, 123))


def test_refresh_sends_only_newer_messages_without_gaps(owner, make_goal, muse, post):
    goal = make_goal(muse)
    page = owner.get(f"/goals/{goal.id}/chat").text
    poll = re.search(r'hx-get="(/goals/[^"]+/chat/live\?after=\d+)&amp;', page)
    assert poll
    post(goal, *(f"Update {number}." for number in range(130)))
    live = owner.get(poll[1]).text
    assert event_ids(live) == list(range(3, 133))
    assert 'hx-swap-oob="beforeend:#messages"' in live
    assert f"/goals/{goal.id}/chat/live?after=132" in live
    assert 'id="message"' not in live
    assert event_ids(owner.get(f"/goals/{goal.id}/chat/live?after=132").text) == []


def test_automatic_approvals_are_not_shown_as_someone_talking(owner, database, clock, make_goal, muse):
    goal = make_goal(muse, decision_policy=DecisionPolicy.AUTO)
    with database.transaction() as session:
        approvals.propose_decision(session, muse, goal.id, "Take the bus", "Cheap.", now=clock())
    page = owner.get(f"/goals/{goal.id}/chat").text
    assert re.search(r'class="routine"><span><bdi>NightShift</bdi>\s*approved', page)


def test_requests_are_answered_in_the_chat(owner, database, clock, make_goal, muse, make_agent):
    goal = make_goal(muse)
    with database.transaction() as session:
        question = approvals.ask_owner(session, muse, goal.id, "Which week?", ["First", "Last"], now=clock())
        clock.advance(minutes=1)
        for summary in ("Take the bus", "Take the train"):
            approvals.propose_decision(session, muse, goal.id, summary, "Cheap.", now=clock())
        bus, train = approvals.list_pending(session, goal.id)[1:]
    chat = f"/goals/{goal.id}/chat"
    page = owner.get(chat).text
    log = page.split('role="log"')[1]
    assert log.count(">Approve</button>") == 2 and 'value="Last"' in log and "/tasks#request" not in log
    owner.post(chat, {"text": "Last", "answers": str(question.id)})
    assert owner.post(f"/approvals/{bus.id}/decision", {"verdict": "reject", "back": "chat"}).url.path == chat
    again = owner.post(f"/approvals/{bus.id}/decision", {"verdict": "approve", "back": "chat"})
    assert again.status_code == 409 and "already rejected" in again.text
    live = owner.get(f"{chat}/live?after=4").text
    states = re.findall(r'id="state-([^"]+)" hx-swap-oob="true">(.*?)</div>', live, re.S)
    assert [(id, text_of(state)) for id, state in states] == [
        (str(question.id), ""),
        (str(bus.decision_id), "Rejected"),
    ]
    with database.transaction() as session:
        assert [approval.id for approval in approvals.list_pending(session)] == [train.id]


def test_a_typed_message_answers_the_newest_question_it_is_for(owner, database, clock, make_agent, make_goal, connect):
    (muse, token), (grok, _) = make_agent("Muse"), make_agent("Grok")
    goal, other = make_goal(muse, grok), make_goal(muse)
    with database.transaction() as session:
        first = approvals.ask_owner(session, muse, goal.id, "Which week?", now=clock())
        clock.advance(minutes=1)
        second = approvals.ask_owner(session, grok, goal.id, "Bus or train?", now=clock())
        clock.advance(minutes=1)
        elsewhere = approvals.ask_owner(session, muse, other.id, "Pets?", now=clock())
        approvals.propose_decision(session, muse, goal.id, "Take the bus", "Cheap.", now=clock())

    def questions():
        with database.transaction() as session:
            return [approval.id for approval in approvals.list_pending(session) if approval.decision_id is None]

    chat = f"/goals/{goal.id}/chat"
    assert owner.post(chat, {"text": "Yes", "answers": str(elsewhere.id)}).status_code == 404
    assert questions() == [first.id, second.id, elsewhere.id]
    owner.post(chat, {"text": "@Muse the last one"})
    assert questions() == [second.id, elsewhere.id]
    brief = connect(token).ok("get_brief", goal_id=str(goal.id))
    assert re.search(r"answered .?Which week\?.? to you: .*the last one", brief), brief
    owner.post(chat, {"text": "Train"})
    owner.post(chat, {"text": "Thanks"})
    assert questions() == [elsewhere.id]


def test_minor_events_fold_and_nearby_messages_group(owner, database, clock, make_goal, muse, post):
    goal = make_goal(muse)
    with database.transaction() as session:
        for title in ("Bus", "Train", "Car"):
            tasks.add(session, goal.id, title, agent=muse, now=clock())
    post(goal, "One.", "Two.")
    clock.advance(minutes=20)
    post(goal, "Three.")
    page = owner.get(f"/goals/{goal.id}/chat").text
    assert event_ids(page) == list(range(1, 9))
    folded, shown = page.split("<details>")[1].split("</details>")
    assert "4 more changes by you and Muse" in text_of(folded)
    assert "Bus" in folded and "Train" in folded and "Car" not in folded
    assert "Car" in shown
    assert re.findall(r'id="event-(\d+)"[^>]*class="bubble from-agent by-\w+ continues"', page) == ["7"]
    live = owner.get(f"/goals/{goal.id}/chat/live?after=6").text
    assert re.findall(r'id="event-(\d+)"[^>]*class="bubble from-agent by-\w+ continues"', live) == ["7"]


def test_lists_in_messages_are_lists(owner, make_goal, muse, post):
    goal = make_goal(muse)
    post(goal, "Found:\n\n2. Hostel <b>\n   $52\n3) Motel\n- One bed\n\nMore soon.")
    page = owner.get(f"/goals/{goal.id}/chat").text
    assert '<li value="2" dir="auto">Hostel &lt;b&gt;\n$52</li><li value="3" dir="auto">Motel</li></ol>' in page
    assert '<ul><li dir="auto">One bed</li></ul>' in page
    assert '<p dir="auto">More soon.</p>' in page


def test_messages_with_markdown_read_well(owner, make_goal, muse, post):
    goal = make_goal(muse)
    url = "https://a.example/inn"
    post(goal, f"VENICE BEACH, LA: $373\n**$102** a <i>night</i>\n{url}\n\n## Sequoia\nSee [the inn]({url}) or 2 ** 3.")
    page = owner.get(f"/goals/{goal.id}/chat").text
    assert '<p class="heading" dir="auto">VENICE BEACH, LA: $373</p>' in page
    assert '<p dir="auto"><strong>$102</strong> a &lt;i&gt;night&lt;/i&gt;</p>' in page
    assert '<p class="heading" dir="auto">Sequoia</p>' in page
    assert f'See the inn <a class="outside" dir="ltr" href="{url}"' in page and "or 2 ** 3." in page
    assert page.count(f">{url}</a>") == 1


def test_long_messages_fold(owner, make_goal, muse, post):
    goal = make_goal(muse)
    post(goal, "Short.")
    assert "Read more" not in owner.get(f"/goals/{goal.id}/chat").text
    post(goal, "One more line.\n" * 20)
    assert "Read more" in owner.get(f"/goals/{goal.id}/chat").text


def test_a_goal_opens_on_its_chat(owner, make_goal):
    goal = make_goal()
    assert 'id="messages"' in owner.get(f"/goals/{goal.id}").text
    assert "What you asked for" in owner.get(f"/goals/{goal.id}/tasks").text


def test_dots_show_while_an_agent_works(owner, database, clock, muse, make_goal):
    goal = make_goal(muse)
    chat, dots = f"/goals/{goal.id}", "Muse is working"

    def shown(path: str = chat) -> bool:
        return dots in text_of(owner.get(path).text)

    def call(action, *args):
        with database.transaction() as session:
            agent = session.merge(muse)
            agents.mark_seen(agent, now=clock())
            return action(session, agent, *args, now=clock())

    assert not shown()
    task = call(lambda session, agent, now: tasks.add(session, goal.id, "Find lodging", agent=agent, now=now))
    assert shown()
    assert shown(f"{chat}/chat/live")
    assert 'class="dots"' not in owner.get(f"{chat}/chat/live?working={muse.id}").text
    clock.advance(minutes=2)
    assert not shown()

    call(tasks.claim, task.id)
    clock.advance(minutes=4)
    assert shown()
    clock.advance(minutes=12)
    assert not shown()

    call(updates.post, goal.id, "Still looking.")
    assert shown()
    with database.transaction() as session:
        session.get_one(GoalAgent, (goal.id, muse.id)).last_event_offered = events.timeline(session, goal.id)[0].id
    wait = call(waits.start)
    assert not shown()
    call(waits.cancel, wait.id)
    assert not shown()


def test_dots_stay_until_a_message_is_answered(owner, clock, make_agent, make_goal, connect):
    muse, token = make_agent("Muse")
    goal = make_goal(muse)
    chat, dots = f"/goals/{goal.id}", "Muse is working"
    agent = connect(token)
    owner.get(chat)
    owner.post(f"{chat}/chat", {"text": "Any other suggestions?"})
    clock.advance(minutes=4)
    assert dots not in text_of(owner.get(chat).text)
    agent.ok("get_brief", goal_id=str(goal.id))
    clock.advance(minutes=4)
    assert dots in text_of(owner.get(chat).text)
    agent.ok("post_update", goal_id=str(goal.id), text="Three more.")
    clock.advance(minutes=2)
    assert dots not in text_of(owner.get(chat).text)
    owner.post(f"{chat}/chat", {"text": "And cheaper?"})
    agent.ok("get_brief", goal_id=str(goal.id))
    clock.advance(minutes=16)
    assert dots not in text_of(owner.get(chat).text)


def test_the_owner_sees_who_read_a_message_and_did_not_answer(owner, make_agent, make_goal, connect):
    (muse, token), (grok, _) = make_agent("Muse"), make_agent("Grok")
    goal = make_goal(muse, grok)
    chat, agent = f"/goals/{goal.id}", connect(token)

    def seen():
        page = owner.get(f"{chat}/chat/live").text
        return text_of(page.split('id="seen"')[1].split("</p>")[0].split(">", 1)[1])

    owner.get(chat)
    owner.post(f"{chat}/chat", {"text": "Okay neat!"})
    assert seen() == ""
    agent.ok("get_brief", goal_id=str(goal.id))
    assert seen() == ""
    agent.ok("wait_for_news")
    assert seen() == "Seen by Muse"
    agent.ok("post_update", goal_id=str(goal.id), text="One more thing.")
    assert seen() == ""


def test_a_draft_is_dropped_only_after_the_message_arrived(owner, make_goal):
    chat = f"/goals/{make_goal().id}/chat"
    owner.get(chat)
    sent = owner.post(chat, {"text": "Two nights only."}, follow_redirects=False)
    assert sent.headers["location"] == f"{chat}?sent=1"
    owner.client.cookies.clear()
    referer = {"Referer": f"http://testserver{chat}"}
    expired = owner.post(chat, {"text": "Lost?"}, headers=referer, follow_redirects=False)
    assert expired.headers["location"] == f"/login?next={quote(chat, safe='')}"


def test_a_refresh_that_never_answers_is_given_up(owner, make_goal):
    page = owner.get(f"/goals/{make_goal().id}/chat").text
    settings = re.search(r"""name="htmx-config" content='([^']+)'""", page)
    assert settings and 0 < json.loads(settings[1])["timeout"] <= 15_000
