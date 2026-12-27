import base64
import random
import time
from uuid import uuid4

import pytest
from sqlalchemy import insert

from nightshift import brief, limits
from nightshift.brief import TARGET_TOKENS
from nightshift.brief.text import estimate_tokens
from nightshift.models import Event, Task
from nightshift.services import approvals

COUNTER_GROWTH = 20
SENTENCE = "The cabin by the lake is quiet and cheap. "


def prose(length: int) -> str:
    return (SENTENCE * (length // len(SENTENCE) + 1))[:length].strip().ljust(length, "x")


@pytest.mark.parametrize(
    ("text", "measured_tokens"),
    [
        ("Checked three cabins near South Lake Tahoe. The cheapest one sleeps four and allows late arrival.", 18),
        ("0b9c7f3e-52d1-4a86-9e0f-7c1d2b3a4f5e", 34),
        ("https://www.example.com/rooms/48213377?check_in=2026-01-09&check_out=2026-01-11&guests=4&ref=a8Fz0Q", 44),
        ("我查看了太浩湖附近的三间小屋，最便宜的一间可以住四个人，包括清洁费在内价格最低。", 49),
        ("Нашёл три варианта жилья рядом с озером, самый дешёвый стоит меньше остальных с учётом уборки.", 50),
        ("በሐይቁ አቅራቢያ ሦስት ጎጆዎችን ተመልክቻለሁ።", 74),
        ("🏔🚗💵🏕🎿🧊🛶🌲", 23),
        (base64.b64encode(random.Random(1).randbytes(75)).decode(), 68),
    ],
)
def test_estimate_is_not_below_real_tokenizers(text, measured_tokens):
    assert estimate_tokens(text) >= measured_tokens


def fill_current_work(office, text) -> None:
    for agent in (office.muse, office.grok):
        for _ in range(limits.HELD_TASKS_PER_AGENT):
            held = office.add(text(limits.TITLE), text(limits.DETAILS), by=office.grok)
            office.claim(agent, held)
            office.post(office.grok, text(limits.UPDATE_TEXT), held)
    for _ in range(10):
        office.add(text(limits.TITLE), text(limits.DETAILS), by=office.grok)


def add_history(office, text, *, rounds: int) -> None:
    with office.batch():
        for _ in range(rounds):
            done = office.add(text(limits.TITLE), text(limits.DETAILS), by=office.grok)
            office.claim(office.grok, done)
            office.finish(office.grok, done, text(limits.RESULT))
            office.post(office.grok, text(limits.UPDATE_TEXT))
            request = office.do(approvals.ask_owner, office.grok, office.goal_id, text(limits.QUESTION))
            office.do(approvals.answer_question, request.id, text(limits.ANSWER))


def test_history_does_not_make_a_brief_longer(office):
    add_history(office, prose, rounds=30)
    fill_current_work(office, prose)
    assert estimate_tokens(office.read(office.muse)) <= TARGET_TOKENS


@pytest.mark.parametrize("text", [prose, lambda length: str(uuid4()) * (length // 36), lambda length: "山" * length])
def test_history_is_capped_even_with_long_goal_text(office, text):
    office.open_goal(
        title=text(limits.TITLE),
        definition_of_done=text(limits.DEFINITION_OF_DONE),
        constraints=text(limits.CONSTRAINTS),
    )
    add_history(office, text, rounds=2)
    short_history = estimate_tokens(office.read(office.muse))
    add_history(office, text, rounds=20)
    long_history = estimate_tokens(office.read(office.muse))
    assert long_history <= max(TARGET_TOKENS, short_history + COUNTER_GROWTH)


def test_protected_text_is_never_cut(office):
    constraints = prose(limits.CONSTRAINTS)
    office.open_goal(constraints=constraints)
    summaries = [f"{number} {prose(limits.SUMMARY - 10)}" for number in range(10)]
    questions = [f"{number} {prose(limits.QUESTION - 10)}" for number in range(limits.PENDING_REQUESTS_PER_AGENT)]
    options = [f"{number} {prose(limits.OPTION - 10)}" for number in range(limits.OPTIONS_COUNT)]
    for summary in summaries:
        office.propose(office.grok, summary)
        office.approve(summary, prose(limits.ANSWER))
    for question in questions:
        office.ask(office.grok, question, options)
    office.post(office.muse, "Newest update")
    task = office.add("Find lodging")
    text = office.read(office.grok)
    assert estimate_tokens(text) > TARGET_TOKENS
    assert constraints in text
    assert all(f"«{shown}»" in text for shown in [*summaries, *questions, *options])
    assert "Newest update" in text and str(task.id) in text


def test_oldest_updates_are_cut_first(office, section):
    with office.batch():
        for number in range(200):
            office.post(office.grok, f"Update {number:03} {SENTENCE}")
    task = office.add("Find lodging")
    text = office.read(office.muse)
    changes = section(text, "What changed since you last looked")
    shown = [number for number in range(200) if f"Update {number:03}" in changes]
    assert len(shown) >= 5 and shown == list(range(200 - len(shown), 200))
    assert f"({200 - len(shown)} older not shown)" in changes
    assert str(task.id) in text


def test_ten_thousand_events_build_quickly(office):
    now = office.clock()
    goal_id, grok = office.goal_id, office.grok.id
    task_rows = [
        {
            "id": uuid4(),
            "goal_id": goal_id,
            "title": f"Task {number}",
            "details": prose(1000),
            "status": "done" if number < 250 else "open",
            "claimed_by": grok if number < 250 else None,
            "result": prose(2000) if number < 250 else None,
            "created_by": grok,
            "created_at": now,
        }
        for number in range(500)
    ]
    kinds = ["update_posted", "task_released", "task_claimed", "task_added"]
    event_rows = [
        {
            "goal_id": goal_id,
            "actor_type": "agent",
            "actor_id": grok,
            "type": "task_done" if number < 250 else kinds[number % 4],
            "payload": {
                "task_id": str(task_rows[number % 500]["id"]),
                "title": "Task",
                "text": prose(1500),
                "result": prose(1500),
            },
            "created_at": now,
        }
        for number in range(10_000)
    ]
    with office.database.transaction() as session:
        session.execute(insert(Task), task_rows)
        session.execute(insert(Event), event_rows)
    text, timings = "", []
    for _ in range(5):
        start = time.perf_counter()
        with office.database.transaction() as session:
            text = brief.build(session, office.muse, goal_id, now=now)
        timings.append(time.perf_counter() - start)
    assert estimate_tokens(text) <= TARGET_TOKENS
    assert min(timings) < 0.2


def test_random_ids_never_change_the_estimate():
    ids = ("abcdefab-abcd-abcd-abcd-abcdefabcdef", "01234567-0123-4123-8123-0123456789ab")
    assert len({estimate_tokens(f"task_id: {found}") for found in ids}) == 1
