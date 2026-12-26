from concurrent.futures import ThreadPoolExecutor

import pytest

from nightshift.errors import Conflict, NotFound
from nightshift.services import goals, updates

CHANGES = "What changed since you last looked"


def test_changes_repeat_until_the_agent_writes(office, section):
    office.post(office.grok, "Cabin is $90")
    first = office.read(office.muse)
    assert "Cabin is $90" in section(first, CHANGES)
    assert office.read(office.muse) == first

    office.post(office.muse, "Thanks")
    assert section(office.read(office.muse), CHANGES) == "Nothing new."
    assert "Thanks" in section(office.read(office.grok), CHANGES)


def test_a_failed_write_does_not_hide_changes(office, section):
    task = office.add("Find lodging")
    office.claim(office.grok, task)
    office.post(office.grok, "Cabin is $90")
    office.read(office.muse)
    before = office.cursor(office.muse)
    with pytest.raises(Conflict):
        office.claim(office.muse, task)
    assert office.cursor(office.muse) == before
    assert "Cabin is $90" in section(office.read(office.muse), CHANGES)


def test_events_between_the_brief_and_the_write_are_not_lost(office, section):
    office.post(office.grok, "Early news")
    office.read(office.muse)
    office.post(office.grok, "Late news")
    office.post(office.muse, "My own note")
    changes = section(office.read(office.muse), CHANGES)
    assert "Late news" in changes
    assert "Early news" not in changes and "My own note" not in changes


def test_a_write_without_a_brief_hides_nothing(office, section):
    office.post(office.grok, "Cabin is $90")
    office.post(office.muse, "Hello")
    assert "Cabin is $90" in section(office.read(office.muse), CHANGES)


def test_many_own_events_do_not_push_out_news(office, section):
    office.post(office.grok, "Cabin is $90")
    with office.batch():
        for number in range(150):
            office.post(office.muse, f"Note {number}")
    changes = section(office.read(office.muse), CHANGES)
    assert "Cabin is $90" in changes and "Note" not in changes


def test_routine_events_are_counted_not_listed(office, section):
    first, second = (office.add(f"Task {number}", by=office.grok) for number in (1, 2))
    office.claim(office.grok, first)
    office.claim(office.grok, first)
    office.ask(office.grok, "Pets?")
    changes = section(office.read(office.muse), CHANGES)
    assert changes == "Also: 2 tasks added, 1 task claimed, 1 question asked."
    assert str(second.id) in office.read(office.muse)


def test_losing_a_claim_is_news_only_to_the_agent_that_held_it(office, section):
    task = office.add("Find lodging")
    office.claim(office.muse, task, lease_minutes=1)
    office.clock.advance(hours=1)
    office.claim(office.grok, task)
    assert 'your claim on "Find lodging" expired' in section(office.read(office.muse), CHANGES)
    assert section(office.read(office.grok), CHANGES) == "Also: 1 task added, 1 task claimed, 1 claim expired."


def test_removing_an_agent_explains_the_reopened_task(office, section):
    task = office.add("Find lodging")
    office.claim(office.grok, task)
    office.do(goals.remove_agent, office.goal_id, office.grok.id)
    changes = section(office.read(office.muse), CHANGES)
    assert '"Find lodging" is open again because Grok no longer has access' in changes


def test_own_automatic_approval_is_not_news(office, section):
    office.open_goal(decision_policy="auto")
    office.propose(office.muse, "Stay at Pine Cabin")
    text = office.read(office.muse)
    assert section(text, CHANGES) == "Nothing new."
    assert "(proposed by you, approved automatically)" in section(text, "Approved decisions")


def test_notes_on_a_task_reach_whoever_picks_it_up(office, section):
    task = office.add("Find lodging")
    office.claim(office.grok, task)
    office.post(office.grok, "Called two hotels", task)
    office.release(office.grok, task, "Two hotels left to call")
    office.read(office.muse)
    office.claim(office.muse, task)
    held = section(office.read(office.muse), "Tasks you hold")
    assert "Given up by Grok 1m ago: «Two hotels left to call»" in held
    office.post(office.muse, "One hotel left to call", task)
    assert "Latest note by you just now: «One hotel left to call»" in section(
        office.read(office.muse), "Tasks you hold"
    )


def test_events_written_while_briefs_are_read_are_never_skipped(office, database, clock):
    def post(number):
        with database.transaction() as session:
            updates.post(session, office.grok, office.goal_id, f"News {number:02}.", now=clock())

    def read_and_write(number):
        text = office.read(office.muse)
        with database.transaction() as session:
            updates.post(session, office.muse, office.goal_id, f"Note {number}", now=clock())
        return text

    with ThreadPoolExecutor(6) as pool:
        posts = [pool.submit(post, number) for number in range(20)]
        reads = [pool.submit(read_and_write, number) for number in range(10)]
        texts = [read.result() for read in reads]
        for future in posts:
            future.result()
    texts.append(office.read(office.muse))
    assert all(any(f"News {number:02}." in text for text in texts) for number in range(20))


def test_an_agent_removed_from_the_goal_cannot_read_it(office):
    office.do(goals.remove_agent, office.goal_id, office.muse.id)
    with pytest.raises(NotFound):
        office.read(office.muse)
