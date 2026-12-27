import re

from nightshift.services import updates


def test_search_finds_every_word_on_any_goal(owner, database, clock, make_agent, make_goal):
    muse, _ = make_agent("Muse")
    trip, other = make_goal(muse, title="Trip"), make_goal(muse, title="Dentist <b>")
    with database.transaction() as session:
        updates.post(session, muse, trip.id, "The Sea Hostel costs $52 a night.", now=clock())
        updates.post(session, muse, other.id, "Dr <i>Hostel</i> is 100% booked.", now=clock())
        updates.post_as_owner(session, trip.id, "Any cheaper hostels?", now=clock())
    page = owner.get("/search?q=hostel").text
    assert "3 messages" in page and "Dentist &lt;b&gt;" in page and "<i>" not in page
    page = owner.get("/search?q=NIGHT+sea").text
    assert "1 message<" in page and "<mark>Sea</mark>" in page
    link = re.search(r'href="(/goals/[^"]+#(event-\d+))"', page)
    assert link and f'id="{link[2]}"' in owner.get(link[1]).text
    assert "1 message<" in owner.get("/search?q=100%25").text
    assert "No message matches" in owner.get("/search?q=_____").text


def test_search_forgives_typos_but_puts_exact_matches_first(owner, database, clock, make_agent, make_goal):
    muse, _ = make_agent("Muse")
    goal = make_goal(muse)
    with database.transaction() as session:
        for text in ("Monteray, as you spelled it.", "Go to Monterey for $349.", "The bus is full."):
            updates.post(session, muse, goal.id, text, now=clock())
    page = owner.get("/search?q=monteray").text
    assert "2 messages" in page and "bus is full" not in page
    assert page.index("<mark>Monteray</mark>") < page.index("<mark>Monterey</mark>")
    assert "No message matches" in owner.get("/search?q=bis").text


def test_an_empty_search_is_just_the_form(owner):
    page = owner.get("/search?q=%20%00").text
    assert 'name="q"' in page and "No message" not in page


def test_search_needs_the_owner(browser):
    assert browser.get("/search?q=x", follow_redirects=False).status_code == 303
