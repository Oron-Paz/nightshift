from fastapi.testclient import TestClient

from nightshift import brief
from nightshift.app import create_app
from nightshift.services import tasks


def test_app_starts(settings, database):
    with TestClient(create_app(settings)) as client:
        assert client.get("/healthz").json() == {"status": "ok"}


def test_claim_appears_in_the_other_agents_brief(database, clock, make_agent, make_goal):
    (muse, _), (grok, _) = make_agent("Muse"), make_agent("Grok")
    goal = make_goal(muse, grok)
    with database.transaction() as session:
        task = tasks.add(session, goal.id, "Find lodging", agent=muse, now=clock())
        tasks.claim(session, muse, task.id, now=clock())
    with database.transaction() as session:
        text = brief.build(session, grok, goal.id, now=clock())
    assert "Muse: «Find lodging» until 2026-01-05 15:00 UTC" in text
    print(text)
