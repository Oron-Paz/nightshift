import os
import re
from pathlib import Path

import pytest

from nightshift.brief import TARGET_TOKENS
from nightshift.brief.text import estimate_tokens

UPDATE = "NIGHTSHIFT_UPDATE_SNAPSHOTS"
IDENTIFIER = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")


@pytest.fixture
def matches_snapshot(request):
    def check(text: str) -> None:
        assert estimate_tokens(text) <= TARGET_TOKENS
        known: dict[str, str] = {}
        stable = IDENTIFIER.sub(lambda m: known.setdefault(m[0], f"00000000-0000-0000-0000-{len(known) + 1:012}"), text)
        path = Path(__file__).with_name(f"{request.node.name.removeprefix('test_')}.txt")
        if os.environ.get(UPDATE):
            path.write_text(stable + "\n")
        assert path.exists(), f"Run {UPDATE}=1 uv run pytest tests/brief to create {path.name}"
        assert stable + "\n" == path.read_text(), f"Run {UPDATE}=1 uv run pytest tests/brief if this change is intended"

    return check


def test_new_goal(office, matches_snapshot):
    matches_snapshot(office.read(office.muse))


def make_busy(office) -> None:
    muse, grok = office.muse, office.grok
    office.complete(grok, "Check road conditions", "Highway 50 is open. Chains are required after snow.")
    lodging = office.add("Find lodging", "Two nights, 9 to 11 January, for 4 people.")
    transport = office.add("Compare transport", "Car rental against the bus.", by=muse)
    food = office.add("Plan meals", by=grok)
    office.add("List free activities", "Must work in snow.", by=muse)
    office.claim(muse, lodging)
    office.post(muse, "Pine Cabin is $140 a night with a kitchen. Still need to check Lakeside Motel.", lodging)
    office.claim(grok, transport)
    office.claim(grok, food, lease_minutes=30)
    office.post(grok, "The bus is $45 return per person.", transport)
    office.release(grok, food, "Waiting to know if the cabin has a kitchen.")
    office.propose(muse, "Stay at Pine Cabin for $140 a night")
    office.approve("Stay at Pine Cabin for $140 a night", "Fine, but only if it can be cancelled for free.")
    office.propose(grok, "Rent an SUV for $210")
    office.reject("Rent an SUV for $210", "Too expensive. Use the bus or a small car.")
    office.ask(grok, "Is anyone vegetarian?")
    office.answer("Is anyone vegetarian?", "Yes, one person.")
    office.ask(muse, "Can we leave on Friday at noon?", ["Yes", "No, after 17:00"])


def test_busy_goal(office, matches_snapshot):
    make_busy(office)
    office.clock.advance(hours=2)
    matches_snapshot(office.read(office.muse))


def test_goal_with_1000_events(office, matches_snapshot):
    with office.batch():
        for number in range(1, 176):
            office.complete(
                office.grok, f"Price option {number}", f"Option {number} costs ${100 + number} a night. " * 5
            )
            office.post(office.grok, f"Checked listing {number}: https://example.com/rooms/{number}?guests=4&nights=2")
        hotels = [office.add(f"Call hotel {number}", by=office.grok) for number in range(1, 21)]
        for hotel in hotels * 7:
            office.claim(office.grok, hotel)
            office.release(office.grok, hotel, "Nobody answered.")
    matches_snapshot(office.read(office.muse))


def test_returning_after_a_week(office, matches_snapshot):
    make_busy(office)
    office.read(office.muse)
    office.post(office.muse, "Lakeside Motel is $155, so Pine Cabin is the better choice.")
    for day in range(1, 8):
        office.clock.advance(days=1)
        office.complete(
            office.grok, f"Compare grocery stores, part {day}", f"Store {day} is ${60 + day} for the weekend."
        )
        office.post(office.grok, f"Snow forecast for day {day}: {day * 3} cm.")
    office.answer("Can we leave on Friday at noon?", "No, after 17:00")
    matches_snapshot(office.read(office.muse))
