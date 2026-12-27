import re

import pytest

from nightshift import previewing
from nightshift.models import LinkPreview
from nightshift.services import approvals, tasks, updates
from nightshift.services.approvals import Choice

PAGE = "https://www.stay.example/hotels/sea-hostel.html"
HTML = """<meta property="og:title" content="Sea Hostel"><meta property="og:description" content="By the beach">
<script type="application/ld+json">
{"@type":"Product","name":"Bed","offers":{"price":52,"priceCurrency":"USD"}}</script>"""


@pytest.fixture
def goal(make_agent, make_goal):
    return make_goal(make_agent("Muse")[0])


@pytest.fixture
def settle(owner):
    return lambda: previewing.work(owner.client.app.state.context)


@pytest.fixture
def say(database, clock, goal):
    def post(text: str) -> None:
        with database.transaction() as session:
            updates.post_as_owner(session, goal.id, text, now=clock())

    return post


def cards(page: str) -> str:
    return "".join(re.findall(r'<ul class="link-cards.*?</ul>', page, re.DOTALL))


def test_a_card_loads_by_itself_and_then_stops_asking(owner, other_sites, goal, say, settle):
    other_sites.serve(PAGE, HTML)
    say(f"What about {PAGE}?")
    page = owner.get(f"/goals/{goal.id}").text
    assert other_sites.requests == []
    assert f'<a class="outside" dir="ltr" href="{PAGE}" target="_blank" rel="noopener noreferrer nofollow">' in page
    assert "hotels / sea hostel" in cards(page)
    assert "Getting a preview" in cards(page)
    refresh = re.search(r'hx-get="([^"]+/chat/links[^"]+)"', page)
    assert refresh
    settle()
    fresh = owner.get(refresh[1]).text
    for words in ("Sea Hostel", "By the beach", "$52", "stay.example"):
        assert words in cards(fresh)
    assert "hx-get" not in fresh


def test_a_refused_page_gets_an_honest_card(owner, other_sites, goal, say, settle):
    other_sites.serve(PAGE, "<title>Access Denied</title>", status=403)
    say(PAGE)
    settle()
    card = cards(owner.get(f"/goals/{goal.id}").text)
    assert "hotels / sea hostel" in card
    assert "No preview from this site" in card
    assert "Access Denied" not in card
    assert "hx-get" not in card


def test_a_preview_is_fetched_again_after_a_day_when_someone_looks(owner, other_sites, clock, goal, say, settle):
    other_sites.serve(PAGE, HTML)
    say(PAGE)
    settle()
    clock.advance(hours=25)
    settle()
    assert len(other_sites.requests) == 1
    owner.log_in()
    old = cards(owner.get(f"/goals/{goal.id}").text)
    assert "Sea Hostel" in old and "$52" not in old and "hx-get" in old
    other_sites.serve(PAGE, HTML.replace("52", "60"))
    settle()
    assert "$60" in owner.get(f"/goals/{goal.id}").text


def test_results_and_requests_have_cards_too(owner, database, clock, other_sites, make_agent, make_goal, settle):
    muse, _ = make_agent("Muse")
    goal = make_goal(muse)
    other_sites.serve(PAGE, HTML)
    with database.transaction() as session:
        task = tasks.add(session, goal.id, "Find a room", now=clock())
        tasks.claim(session, muse, task.id, now=clock())
        tasks.finish(session, muse, task.id, "done", f"1. Sea {PAGE}", now=clock())
        approvals.propose_decision(session, muse, goal.id, "Stay by the sea", PAGE, now=clock())
    settle()
    assert len(other_sites.requests) == 1
    assert cards(owner.get(f"/goals/{goal.id}/tasks").text).count("Sea Hostel") == 2
    assert cards(owner.get(f"/goals/{goal.id}").text).count("Sea Hostel") == 2
    assert cards(owner.get("/").text).count("Sea Hostel") == 1


def test_a_choice_shows_the_picture_of_its_own_page(owner, database, clock, other_sites, make_agent, make_goal, settle):
    muse, _ = make_agent("Muse")
    goal = make_goal(muse)
    picture = b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR" + (640).to_bytes(4) + (400).to_bytes(4)
    other_sites.serve(PAGE, HTML + '<meta property="og:image" content="https://www.stay.example/sea.png">')
    other_sites.serve("https://www.stay.example/sea.png", picture, content_type="image/png")
    choices = [Choice("Camp", "$20", "Cheapest."), Choice("Hostel", "$52", "By the beach.", PAGE, recommended=True)]
    with database.transaction() as session:
        approvals.propose_decision(session, muse, goal.id, "Where to stay", "It's close.", choices, now=clock())
    assert "link-picture" not in owner.get("/").text
    settle()
    _, camp, hostel = re.split(r'<div class="pick(?: is-recommended)?">', owner.get("/").text)
    assert "<img" not in camp and "<img" in hostel


def test_text_around_a_link_is_unchanged(owner, goal, say):
    say("Compare\n1. <b>Sea</b> (https://a.example/x), $52\n2. https://b.example/y.")
    page = owner.get(f"/goals/{goal.id}").text
    assert re.search(
        r'<li value="1" dir="auto">&lt;b&gt;Sea&lt;/b&gt; \(<a [^>]+>https://a.example/x</a>\), \$52</li>', page
    )
    assert ">https://b.example/y</a>.</li>" in page


def test_only_links_on_that_goal_can_be_refreshed(owner, goal, make_goal, say):
    say(PAGE)
    page = owner.get(f"/goals/{goal.id}").text
    event = re.search(r"links\?event=(\d+)", page)
    assert event
    other = make_goal()
    assert owner.get(f"/goals/{other.id}/chat/links?event={event[1]}").status_code == 404
    assert owner.get(f"/goals/{goal.id}/chat/links?event=999").status_code == 404


def test_the_switch_in_settings_removes_cards(owner, database, goal, say):
    say(PAGE)
    page = owner.get("/settings").text
    assert re.search(r'name="show_link_previews" value="true" checked', page)
    form = {"theme": "system", "check_in_hours": 4, "decision_policy": "owner", "requests_per_agent": 3}
    owner.post("/settings", {**form, "tasks_per_agent": 3, "agent_wakes_per_day": 5})
    assert 'value="true" checked' not in owner.get("/settings").text
    page = owner.get(f"/goals/{goal.id}").text
    assert f'href="{PAGE}"' in page
    assert cards(page) == ""


def test_links_from_before_previews_are_queued_when_shown(owner, database, goal, say):
    say(PAGE)
    with database.transaction() as session:
        session.query(LinkPreview).delete()
    owner.get(f"/goals/{goal.id}")
    with database.transaction() as session:
        assert session.query(LinkPreview).count() == 1
