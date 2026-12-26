import html
import re
from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import select

from nightshift.models import Goal, GoalStatus, NoteKind
from nightshift.services import approvals, goals, notes, tasks

GOAL = {"title": "Plan Tahoe", "definition_of_done": "A plan.", "constraints": "Under $400."}


def text_of(page: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", page)).split())


def test_every_page_says_what_to_do_when_empty(owner):
    assert "Start with a goal" in owner.get("/").text
    assert "You have no agents yet" in owner.get("/goals/new").text
    assert "Each always-on agent you connect" in owner.get("/agents").text


def test_home_shows_progress_and_what_is_missing(owner, database, clock, make_agent, make_goal):
    goal = make_goal()
    page = text_of(owner.get("/").text)
    assert "You have no agents" in page
    muse, _ = make_agent("Muse")
    with database.transaction() as session:
        goals.add_agent(session, goal.id, muse.id, now=clock())
        task = tasks.add(session, goal.id, "Find lodging", now=clock())
        tasks.add(session, goal.id, "Find a bus", now=clock())
        tasks.claim(session, muse, task.id, now=clock())
        tasks.finish(session, muse, task.id, "done", "Found it.", now=clock())
    page = owner.get("/").text
    assert "You have no agents" not in page
    assert "1 of 2 tasks done" in text_of(page)
    assert "Muse (agent) finished Find lodging Plan a trip , just now" in text_of(page)
    assert "Found it." not in page
    assert "1 task is ready for the next agent that checks in." in text_of(page)
    assert "Result from Muse (agent)" in text_of(owner.get(f"/goals/{goal.id}/tasks").text)


def test_create_goal_approve_decision_and_read_it_in_the_chat(owner, database, clock, make_agent):
    muse, _ = make_agent("Muse")
    created = owner.post("/goals", {**GOAL, "agent_ids": str(muse.id)})
    assert created.status_code == 200
    assert "Goal created." in created.text
    with database.transaction() as session:
        goal = session.scalars(select(Goal)).one()
        approvals.propose_decision(session, muse, goal.id, "Book the cabin", "It's the cheapest.", now=clock())
        approval = approvals.list_pending(session)[0]

    assert "1 thing needs your answer" in owner.get("/").text
    assert "It&#39;s the cheapest." in owner.get("/").text
    done = owner.post(f"/approvals/{approval.id}/decision", {"verdict": "approve", "note": "Two nights only."})
    assert "Decision approved." in done.text
    assert "Nothing needs you right now" in done.text

    page = text_of(owner.get(f"/goals/{goal.id}/chat").text)
    assert "approved Book the cabin Two nights only." in page
    assert "proposed Book the cabin" in page
    assert "You created the goal Plan Tahoe" in page


def test_a_refused_goal_keeps_what_was_typed(owner, make_agent):
    muse, _ = make_agent("Muse")
    typed = {**GOAL, "title": " ", "due": "2026-02-01T10:00", "due_offset": "-60", "decision_policy": "auto"}
    response = owner.post("/goals", {**typed, "agent_ids": str(muse.id)})
    assert response.status_code == 422
    assert "Title can&#39;t be empty." in response.text
    for kept in ("A plan.", "Under $400.", 'value="2026-02-01T10:00"', 'value="-60"', 'value="auto" checked'):
        assert kept in response.text
    assert f'value="{muse.id}" checked' in response.text


def test_deadline_is_read_in_the_browsers_time_zone(owner, database):
    owner.post("/goals", {**GOAL, "due": "2026-02-01T10:00", "due_offset": "480"})
    with database.transaction() as session:
        goal = session.scalars(select(Goal)).one()
        assert goal.deadline == datetime(2026, 2, 1, 18, tzinfo=UTC)
    assert 'value="2026-02-01T18:00"' in owner.get(f"/goals/{goal.id}/edit").text
    for bad in (
        {"due": "soon"},
        {"due": "2026-02-01T10:00", "due_offset": "99999"},
        {"due": "9999-12-31T23:59", "due_offset": "60"},
    ):
        assert "Deadline needs a date" in owner.post("/goals", {**GOAL, **bad}).text


def test_edit_goal_and_its_agents(owner, database, make_agent, make_goal):
    (muse, _), (grok, _) = make_agent("Muse"), make_agent("Grok")
    goal = make_goal(muse)
    owner.post(f"/goals/{goal.id}/edit", {**GOAL, "title": "New title", "agent_ids": str(grok.id)})
    with database.transaction() as session:
        assert goals.get(session, goal.id).title == "New title"
        assert [agent.name for agent in goals.members(session, goal.id)] == ["Grok"]
    refused = owner.post(f"/goals/{goal.id}/edit", {**GOAL, "definition_of_done": "", "title": "Kept"})
    assert refused.status_code == 422
    assert 'value="Kept"' in refused.text


def test_goal_status_buttons(owner, database, make_goal):
    goal = make_goal()
    for status in ("paused", "active", "done", "cancelled"):
        page = owner.post(f"/goals/{goal.id}/status", {"status": status}).text
        assert f"status-{status}" in page
    assert owner.post(f"/goals/{goal.id}/status", {"status": "nonsense"}).status_code == 422


def test_tasks_show_who_holds_them_and_until_when(owner, database, clock, make_agent, make_goal):
    muse, _ = make_agent("Muse")
    goal = make_goal(muse)
    owner.post(f"/goals/{goal.id}/tasks", {"title": "Find lodging", "details": "Near the lake"})
    with database.transaction() as session:
        task = tasks.list_for_goal(session, goal.id)[0]
        tasks.claim(session, muse, task.id, 60, now=clock())
    assert "Muse is working on Find lodging ." in text_of(owner.get(f"/goals/{goal.id}").text)
    page = text_of(owner.get(f"/goals/{goal.id}/tasks").text)
    assert "In progress 1 Find lodging Muse has this until 2026-01-05 10:00 UTC , in 1 h Added by you" in page
    clock.advance(hours=2)
    assert "Muse ran out of time 1 h ago" in text_of(owner.get(f"/goals/{goal.id}/tasks").text)
    assert "Cancelled (1)" in owner.post(f"/goals/{goal.id}/tasks/{task.id}/cancel").text
    again = owner.post(f"/goals/{goal.id}/tasks/{task.id}/cancel")
    assert again.status_code == 409
    assert "already cancelled" in again.text


def test_a_refused_task_keeps_what_was_typed(owner, make_goal):
    goal = make_goal()
    response = owner.post(f"/goals/{goal.id}/tasks", {"title": "Fine", "details": "x" * 2001})
    assert response.status_code == 422
    assert 'value="Fine"' in response.text
    assert "The limit is 2000" in response.text
    assert "data-unsaved" in response.text


def test_browser_line_endings_count_once(owner, database, make_goal):
    goal = make_goal()
    owner.post(f"/goals/{goal.id}/tasks", {"title": "Lines", "details": "a\r\n" * 900 + "b"})
    with database.transaction() as session:
        assert tasks.list_for_goal(session, goal.id)[0].details == "a\n" * 900 + "b"


def test_members_can_be_added_and_removed(owner, make_agent, make_goal):
    muse, _ = make_agent("Muse")
    goal = make_goal()
    assert "Agent added." in owner.post(f"/goals/{goal.id}/members", {"agent_id": str(muse.id)}).text
    assert "Agent removed." in owner.post(f"/goals/{goal.id}/members/{muse.id}/remove").text
    missing = owner.post(f"/goals/{goal.id}/members/{muse.id}/remove")
    assert missing.status_code == 404
    assert "isn&#39;t on this goal" in missing.text


def test_live_refresh_swaps_only_what_changes(owner, make_agent, make_goal):
    goal = make_goal(make_agent("Muse")[0])
    always = {"waiting-count", "side-goals"}
    for path, sections in (
        ("/live", {"announcer", "requests", "goal-list", "latest"}),
        (f"/goals/{goal.id}/live", {"announcer", "requests", "progress", "latest"}),
        (f"/goals/{goal.id}/live?tab=tasks", {"tasks", "decisions"}),
    ):
        live = owner.get(path).text
        assert set(re.findall(r'id="([^"]+)"[^>]*hx-swap-oob="true"', live)) == always | sections
        assert "<html" not in live
        assert "What needs doing" not in live


def test_sidebar_lists_unfinished_goals_and_what_waits(owner, database, clock, make_agent, make_goal):
    muse, _ = make_agent("Muse")
    busy, over = make_goal(muse, title="Busy"), make_goal(title="Over")
    with database.transaction() as session:
        approvals.ask_owner(session, muse, busy.id, "Which week?", now=clock())
        goals.set_status(session, over.id, GoalStatus.DONE, now=clock())
    side = text_of(owner.get("/agents").text.split('id="side-goals"')[1].split("</ul>")[0])
    assert "Busy 1 waiting for you" in side
    assert "Over" not in side


def test_goal_context_shows_its_own_and_the_shared(owner, database, clock, make_goal):
    goal, other = make_goal(), make_goal(title="Other")
    with database.transaction() as session:
        for title, goal_id in (("Mine", goal.id), ("Shared", None), ("Elsewhere", other.id)):
            notes.create(session, NoteKind.GUIDE, title, "Text.", goal_id=goal_id, now=clock())
    page = text_of(owner.get(f"/goals/{goal.id}/context").text)
    assert page.index("Only for this goal") < page.index("Mine") < page.index("Shared with every goal")
    assert "Elsewhere" not in page


def test_missing_goal_is_explained_to_a_person(owner):
    for path in (f"/goals/{uuid4()}", f"/goals/{uuid4()}/edit"):
        response = owner.get(path)
        assert response.status_code == 404
        assert "doesn&#39;t exist" in response.text
        assert "get_brief" not in response.text
