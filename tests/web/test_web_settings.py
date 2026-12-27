import pytest

from nightshift.errors import Conflict
from nightshift.services import approvals, preferences, tasks
from nightshift.web.connecting import standing_instruction

SETTINGS = {
    "theme": "dark",
    "check_in_hours": "6",
    "decision_policy": "auto",
    "requests_per_agent": "1",
    "tasks_per_agent": "1",
    "agents_write_guides": "true",
    "agent_wakes_per_day": "0",
}


def test_saved_settings_change_the_pages(owner):
    assert "data-theme" not in owner.get("/settings").text
    page = owner.post("/settings", SETTINGS).text
    assert "Settings saved." in page
    assert 'data-theme="dark"' in page
    assert "Every 6 hours, on your own," in page
    assert 'value="auto" checked' in owner.get("/goals/new").text


def test_saved_limits_apply_to_agents(owner, database, clock, make_agent, make_goal):
    muse, _ = make_agent("Muse")
    goal = make_goal(muse)
    owner.get("/settings")
    owner.post("/settings", SETTINGS)
    with database.transaction() as session:
        first, second = (tasks.add(session, goal.id, title, now=clock()) for title in ("One", "Two"))
        tasks.claim(session, muse, first.id, now=clock())
        approvals.ask_owner(session, muse, goal.id, "Which week?", now=clock())
        with pytest.raises(Conflict):
            tasks.claim(session, muse, second.id, now=clock())
        with pytest.raises(Conflict):
            approvals.ask_owner(session, muse, goal.id, "Which month?", now=clock())


def test_refused_settings_change_nothing(owner, database):
    owner.get("/settings")
    response = owner.post("/settings", {**SETTINGS, "check_in_hours": "25"})
    assert response.status_code == 422
    assert "Hours between check-ins must be between 1 and 24." in response.text
    assert 'value="25"' in response.text
    with database.transaction() as session:
        assert preferences.get(session).check_in_hours == 4


def test_one_hour_reads_naturally():
    assert standing_instruction(1).startswith("Every hour, on your own,")


def test_docs_explain_the_pages(owner):
    page = owner.get("/docs").text
    assert "What each page is for" in page
    assert "Claude Duet" in page
