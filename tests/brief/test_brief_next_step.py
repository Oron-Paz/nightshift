from datetime import timedelta

import pytest

from nightshift.services import tasks


@pytest.fixture
def step(office, section):
    return lambda agent=office.muse: section(office.read(agent), "Suggested next step")


@pytest.mark.parametrize("status", ["paused", "done", "cancelled"])
def test_inactive_goal(office, step, status):
    office.add("Find lodging")
    office.set_status(status)
    assert step() == f"This goal is {status}. Don't work on it. Stop here."
    assert f"Status: {status}. Don't work on this goal." in office.read(office.muse)


def test_no_tasks(step):
    assert "Break the goal into a few small tasks" in step()


def test_all_tasks_cancelled(office, step):
    office.do(tasks.cancel, office.add("Find lodging").id)
    assert "The owner cancelled every task" in step()


def test_held_task_comes_first(office, step):
    office.add("Something else")
    later, sooner = office.add("Later"), office.add("Sooner")
    office.claim(office.muse, later, lease_minutes=600)
    office.claim(office.muse, sooner, lease_minutes=60)
    assert step().startswith(f"Continue your task {sooner.id}")


def test_open_task(office, step):
    task = office.add("Find lodging")
    assert step().startswith(f"Claim task {task.id}")


def test_own_expired_claim_comes_before_other_open_tasks(office, step):
    office.add("Something else")
    task = office.add("Find lodging")
    office.claim(office.muse, task, lease_minutes=30)
    office.clock.advance(hours=1)
    assert step().startswith(f"Your claim on task {task.id} expired")
    assert "Claim task" in step(office.grok)


def test_only_expired_claims_of_others(office, step):
    task = office.add("Find lodging")
    office.claim(office.grok, task, lease_minutes=30)
    office.clock.advance(hours=1)
    assert step().startswith(f"Claim task {task.id}")


def test_a_task_the_agent_gave_up_is_not_suggested_again(office, step):
    given_up = office.add("Find lodging")
    office.claim(office.muse, given_up)
    office.release(office.muse, given_up, "No access")
    assert "already gave up every open task" in step()
    assert step(office.grok).startswith(f"Claim task {given_up.id}")
    other = office.add("Compare transport")
    assert step().startswith(f"Claim task {other.id}")


def test_others_hold_everything(office, step):
    office.claim(office.grok, office.add("Find lodging"))
    office.ask(office.grok, "Pets?")
    assert "Other agents hold the remaining tasks" in step()


def test_everything_waits_for_the_owner(office, step):
    office.complete(office.grok, "Find lodging")
    office.propose(office.grok, "Stay at Pine Cabin")
    assert "waiting for the owner" in step()


def test_rejected_decision(office, step):
    office.complete(office.grok, "Find lodging")
    office.propose(office.grok, "Stay at the Ritz")
    office.reject("Stay at the Ritz", "Too expensive")
    assert "The owner rejected a proposal" in step() and "The owner rejected a proposal" in step(office.grok)

    task = office.add("Compare transport")
    assert step().startswith(f"Claim task {task.id}")
    office.propose(office.grok, "Stay at Pine Cabin")
    assert "rejected" not in step(office.grok)


def test_the_proposer_handles_a_rejection_before_new_work(office, step):
    office.add("Compare transport")
    office.propose(office.grok, "Stay at the Ritz")
    office.reject("Stay at the Ritz")
    assert "The owner rejected a proposal" in step(office.grok)
    assert "Claim task" in step(office.muse)


def test_everything_done(office, step):
    office.complete(office.grok, "Find lodging")
    assert "ask whether the goal is complete" in step()
    office.ask(office.muse, "Is the goal complete?")
    assert "waiting for the owner" in step()
    office.answer("Is the goal complete?", "Almost. Add a packing list.")
    assert "add a task for it" in step()


def test_passed_deadline(office, step):
    office.open_goal(deadline=office.clock() + timedelta(days=1))
    task = office.add("Find lodging")
    office.clock.advance(days=3)
    assert "(passed 2d ago)" in office.read(office.muse)
    assert "Use ask_owner to ask whether to continue" in step()
    office.ask(office.grok, "Should we continue?")
    assert "Stop here until they answer" in step()
    office.answer("Should we continue?", "Yes")
    assert step().startswith(f"Claim task {task.id}")
    office.claim(office.muse, task)
    assert "finish with what you have" in step()
    office.finish(office.muse, task)
    assert "All tasks are finished" in step()
