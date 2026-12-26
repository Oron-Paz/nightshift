import asyncio
from collections import Counter
from itertools import pairwise

import pytest

from nightshift.brief import TARGET_TOKENS
from nightshift.db import Database

from .temporary_database import temporary_database
from .toolbox import Faults
from .world import Outcome, Scenario, World

SEEDS = range(1, 7)
OUTCOMES: dict[Scenario, Outcome] = {}


@pytest.fixture
def simulate(settings, database):
    def run(scenario: Scenario) -> Outcome:
        if scenario not in OUTCOMES:
            OUTCOMES[scenario] = asyncio.run(World(scenario, settings, database).run())
        return OUTCOMES[scenario]

    return run


@pytest.fixture(params=SEEDS, ids=lambda seed: f"seed{seed}")
def outcome(request, simulate) -> Outcome:
    return simulate(Scenario(seed=request.param))


def test_agents_that_are_never_awake_together_finish_the_goal(outcome):
    assert outcome.finished_at
    assert all(earlier.end < later.start for earlier, later in pairwise(outcome.shifts))
    assert len(outcome.events("task_done")) == len(outcome.events("task_added")) == 5


def test_every_agent_contributes(simulate):
    outcome = simulate(Scenario(seed=1, faults=Faults()))
    assert {event.actor_id for event in outcome.history} == outcome.names.keys()


def test_no_task_is_added_or_done_twice(outcome):
    assert max(Counter(event.payload["title"] for event in outcome.events("task_added")).values()) == 1
    assert max(Counter(event.payload["task_id"] for event in outcome.events("task_done")).values()) == 1


def test_each_write_is_recorded_once_however_often_it_was_sent(outcome):
    writes = [call for call in outcome.calls if call.tool != "get_brief"]
    replies = {call.arguments["idempotency_key"]: call.reply for call in writes if not call.refused}
    assert all(replies[call.arguments["idempotency_key"]] == call.reply for call in writes if not call.refused)
    assert len(replies) == sum(event.actor_type == "agent" for event in outcome.history)


def test_retries_and_crashes_really_happen(simulate):
    outcome = simulate(Scenario(seed=1))
    keys = [call.arguments["idempotency_key"] for call in outcome.calls if call.tool != "get_brief"]
    assert len(keys) > len(set(keys))
    assert any(shift.crashed for shift in outcome.shifts)


def test_an_abandoned_claim_is_picked_up_by_another_agent(simulate):
    outcome = simulate(Scenario(seed=1))
    expired = outcome.events("lease_expired")[0]
    task_id = expired.payload["task_id"]
    later = [e for e in outcome.history if e.id > expired.id and e.payload.get("task_id") == task_id]
    assert later[0].type == "task_claimed"
    assert outcome.names[later[0].actor_id] != expired.payload["holder"]
    assert later[-1].type == "task_done"


def test_an_approved_decision_shapes_later_work(outcome):
    approved = outcome.events("decision_approved")[-1]
    later = [event for event in outcome.events("task_done") if event.id > approved.id]
    transport = next(event for event in later if event.payload["title"] == "Plan the transport")
    assert approved.payload["summary"] in transport.payload["result"]


def test_a_rejected_decision_is_not_used(outcome):
    for rejected in outcome.events("decision_rejected"):
        assert all(rejected.payload["summary"] not in done.payload["result"] for done in outcome.events("task_done"))


def test_the_timeline_explains_the_tables_after_every_wake_up(outcome):
    assert outcome.checkpoints > len(outcome.shifts)


@pytest.mark.parametrize("seed", SEEDS)
def test_briefs_stay_within_the_limit_when_agents_write_a_lot(simulate, seed):
    outcome = simulate(Scenario(seed=seed, wordiness=90))
    assert outcome.finished_at
    assert TARGET_TOKENS * 0.8 < outcome.longest_brief <= TARGET_TOKENS


def test_the_same_seed_gives_the_same_run(settings, simulate):
    first = simulate(Scenario(seed=5))
    with temporary_database(settings.database_url) as url:
        database = Database(url)
        elsewhere = settings.model_copy(update={"database_url": url})
        again = asyncio.run(World(Scenario(seed=5), elsewhere, database).run())
        database.dispose()
    assert again.log == first.log
