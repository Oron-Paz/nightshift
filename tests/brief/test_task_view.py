from uuid import uuid4

import pytest

from nightshift import brief
from nightshift.errors import NotFound
from nightshift.services import tasks, updates

LONG_RESULT = "Pine Cabin. " + "Kitchen, parking and wifi. " * 100


def test_a_task_can_be_read_in_full(database, clock, make_agent, make_goal):
    (muse, _), (grok, _) = make_agent("Muse"), make_agent("Grok")
    goal = make_goal(muse, grok)
    with database.transaction() as session:
        task = tasks.add(session, goal.id, "Find lodging", "Two nights", now=clock())
        tasks.claim(session, muse, task.id, now=clock())
        updates.post(session, muse, goal.id, "Two places left to check", task.id, now=clock())
        tasks.finish(session, muse, task.id, "done", LONG_RESULT, now=clock())
        text = brief.build_task(session, grok, task.id)
    assert f"«{LONG_RESULT.strip()}»" in text
    assert 'Details: "Two nights"' in text
    assert "Status: done by Muse" in text
    assert "Muse posted: «Two places left to check»" in text


def test_a_task_on_another_goal_looks_like_one_that_does_not_exist(database, clock, make_agent, make_goal):
    (muse, _), (grok, _) = make_agent("Muse"), make_agent("Grok")
    goal = make_goal(muse)
    with database.transaction() as session:
        task = tasks.add(session, goal.id, "Secret", now=clock())
        messages = set()
        for task_id in (task.id, uuid4()):
            with pytest.raises(NotFound) as error:
                brief.build_task(session, grok, task_id)
            messages.add(str(error.value))
    assert len(messages) == 1


def test_one_goal_is_shown_directly_and_several_are_listed(database, clock, make_agent, make_goal):
    muse, _ = make_agent("Muse")
    with database.transaction() as session:
        assert "no active goals" in brief.start(session, muse, now=clock())
    make_goal(muse, title="First")
    with database.transaction() as session:
        assert "# Goal: First" in brief.start(session, muse, now=clock())
    make_goal(muse, title="Second")
    with database.transaction() as session:
        text = brief.start(session, muse, now=clock())
    assert "- First (goal_id:" in text and "- Second (goal_id:" in text
