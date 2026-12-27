import pytest

from nightshift.models import DecisionPolicy
from nightshift.services import approvals, tasks

HEADING = "While you were away"
POLL = {"hx-request": "true"}


@pytest.fixture
def team(database, clock, make_agent, make_goal):
    muse, _ = make_agent("Muse")
    return muse, make_goal(muse)


@pytest.fixture
def finish(database, clock, team):
    muse, goal = team

    def run(title):
        with database.transaction() as session:
            task = tasks.add(session, goal.id, title, now=clock())
            tasks.claim(session, muse, task.id, now=clock())
            tasks.finish(session, muse, task.id, "done", "Done.", now=clock())
            return task

    return run


@pytest.fixture
def return_after(clock, owner, finish):
    def run(hours):
        owner.get("/")
        clock.advance(hours=1)
        task = finish("Find lodging")
        clock.advance(hours=hours - 1)
        return task

    return run


def test_recap_links_to_what_was_finished(owner, team, return_after):
    task = return_after(9)
    page = owner.get("/").text
    assert HEADING in page
    assert f'href="/goals/{team[1].id}/tasks#result-{task.id}"' in page
    assert f'id="result-{task.id}"' in owner.get(f"/goals/{team[1].id}/tasks").text


def test_a_short_break_is_not_an_absence(owner, return_after):
    return_after(3.9)
    assert HEADING not in owner.get("/").text


def test_nothing_when_nothing_happened(owner, clock, team):
    owner.get("/")
    clock.advance(hours=12)
    assert HEADING not in owner.get("/").text


def test_an_open_tab_that_refreshes_itself_does_not_count_as_a_visit(owner, clock, team, finish):
    owner.get("/")
    finish("Find lodging")
    for _ in range(12):
        clock.advance(hours=1)
        assert HEADING not in owner.get("/live", headers=POLL).text
        owner.get(f"/goals/{team[1].id}/live", headers=POLL)
        owner.get(f"/goals/{team[1].id}/chat/live?after=0", headers=POLL)
    assert HEADING not in owner.get("/").text
    finish("Find food")


def test_polling_does_not_hide_an_absence(owner, clock, return_after):
    return_after(9)
    owner.get("/live", headers=POLL)
    assert HEADING in owner.get("/").text


def test_opening_a_goal_first_keeps_the_recap_for_home(owner, clock, team, return_after):
    return_after(9)
    owner.get(f"/goals/{team[1].id}")
    clock.advance(hours=1)
    assert HEADING in owner.get("/").text


def test_recap_goes_away_once_seen(owner, clock, return_after):
    return_after(9)
    owner.get("/")
    clock.advance(minutes=9)
    assert HEADING in owner.get("/").text
    clock.advance(minutes=1)
    assert HEADING not in owner.get("/").text


def test_recap_can_be_dismissed(owner, new_browser, return_after):
    return_after(9)
    assert HEADING in owner.get("/").text
    assert HEADING not in owner.post("/recap/dismiss").text
    phone = new_browser()
    phone.log_in()
    assert HEADING not in phone.get("/").text


def test_coming_back_to_an_open_tab_shows_the_recap(owner, return_after):
    return_after(9)
    assert HEADING in owner.get("/recap", headers=POLL).text


def test_a_visitor_who_is_not_logged_in_does_not_count(owner, new_browser, clock, return_after):
    return_after(9)
    stranger = new_browser()
    stranger.get("/")
    response = stranger.post("/recap/dismiss", follow_redirects=False)
    assert response.headers["location"].startswith("/login")
    assert HEADING in owner.get("/").text


def test_several_things_become_few_lines(owner, database, clock, team, make_goal, finish):
    muse, goal = team
    free = make_goal(muse, title="Weekly digest", decision_policy=DecisionPolicy.AUTO)
    owner.get("/")
    clock.advance(hours=5)
    for number in range(7):
        finish(f"Task {number}")
    with database.transaction() as session:
        approvals.propose_decision(session, muse, free.id, "Use five papers", "Short.", now=clock())
        approvals.ask_owner(session, muse, goal.id, "Which week?", now=clock())
    clock.advance(hours=5)
    recap = owner.get("/").text.split(HEADING)[1].split("</section>")[0]
    assert "finished 7 tasks" in recap
    assert 'decided on <q dir="auto">Use five papers</q>' in recap
    assert "Which week?" not in recap
    assert recap.count("<li>") == 2


def test_questions_alone_are_not_a_recap(owner, database, clock, team):
    muse, goal = team
    owner.get("/")
    clock.advance(hours=5)
    with database.transaction() as session:
        approvals.ask_owner(session, muse, goal.id, "Which week?", now=clock())
    clock.advance(hours=5)
    page = owner.get("/").text
    assert HEADING not in page and "1 thing needs your answer" in page
