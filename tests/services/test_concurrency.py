from functools import partial
from threading import Event as Signal
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from nightshift import brief, limits
from nightshift.errors import Conflict, NightshiftError, NotFound
from nightshift.models import Agent, Approval, Decision, Event, EventType, GoalAgent, GoalStatus, Task, TaskStatus
from nightshift.services import agents, approvals, goals, idempotency, tasks, updates

RACERS = 8


@pytest.fixture
def team(make_agent):
    return [make_agent(f"Agent {number}")[0] for number in range(RACERS)]


def succeeded(results):
    return [result for result in results if not isinstance(result, NightshiftError)]


def test_one_agent_wins_an_open_task(database, clock, team, make_goal, race, event_types):
    goal = make_goal(*team)
    for _ in range(5):
        with database.transaction() as session:
            task = tasks.add(session, goal.id, "Find lodging", now=clock())
        results = race(*[partial(tasks.claim, agent=agent, task_id=task.id, now=clock()) for agent in team])
        [winner] = succeeded(results)
        with database.transaction() as session:
            assert session.get_one(Task, task.id).claimed_by == winner.claimed_by
        assert all(isinstance(result, Conflict) for result in results if result is not winner)
    assert event_types().count(EventType.TASK_CLAIMED) == 5


def test_one_agent_reclaims_an_expired_lease(database, clock, team, make_goal, race, event_types, last_event):
    goal = make_goal(*team)
    with database.transaction() as session:
        task = tasks.add(session, goal.id, "Find lodging", now=clock())
        tasks.claim(session, team[0], task.id, now=clock())
    before = last_event()
    now = clock.advance(hours=6)
    results = race(*[partial(tasks.claim, agent=agent, task_id=task.id, now=now) for agent in team[1:]])
    assert len(succeeded(results)) == 1
    assert event_types(before) == [EventType.LEASE_EXPIRED, EventType.TASK_CLAIMED]


@pytest.mark.parametrize("finish_first", [True, False])
def test_late_finish_and_reclaim_cannot_both_win(database, clock, team, make_goal, overtake, finish_first):
    goal = make_goal(*team)
    with database.transaction() as session:
        task = tasks.add(session, goal.id, "Find lodging", now=clock())
        tasks.claim(session, team[0], task.id, now=clock())
    now = clock.advance(hours=7)
    finish = partial(tasks.finish, agent=team[0], task_id=task.id, outcome="done", result="Found it", now=now)
    reclaim = partial(tasks.claim, agent=team[1], task_id=task.id, now=now)
    order = (finish, reclaim) if finish_first else (reclaim, finish)
    assert isinstance(overtake(*order), Conflict)
    with database.transaction() as session:
        task = session.get_one(Task, task.id)
        assert (task.status, task.claimed_by) == (
            (TaskStatus.DONE, team[0].id) if finish_first else (TaskStatus.CLAIMED, team[1].id)
        )


def test_approve_and_reject_cannot_both_win(database, clock, team, make_goal, race, event_types):
    goal = make_goal(*team)
    for _ in range(5):
        with database.transaction() as session:
            decision = approvals.propose_decision(session, team[0], goal.id, "Go by train", "Cheaper", now=clock())
        with database.transaction() as session:
            [pending] = approvals.list_pending(session, goal.id)
        resolve = partial(approvals.resolve_decision, approval_id=pending.id, now=clock())
        [winner] = succeeded(race(partial(resolve, approve=True), partial(resolve, approve=False)))
        with database.transaction() as session:
            assert session.get_one(Decision, decision.id).status == winner.status
    resolved = [type for type in event_types() if type in (EventType.DECISION_APPROVED, EventType.DECISION_REJECTED)]
    assert len(resolved) == 5


def test_same_idempotency_key_runs_once(clock, team, make_goal, race, event_types):
    goal = make_goal(*team)

    def add(session):
        def action():
            return str(tasks.add(session, goal.id, "Find lodging", agent=team[0], now=clock()).id)

        return idempotency.run(session, team[0], "key", {"title": "Find lodging"}, action, now=clock())

    assert len(set(race(*[add] * RACERS))) == 1
    assert event_types().count(EventType.TASK_ADDED) == 1


def test_pending_limit_holds_under_concurrency(clock, team, make_goal, race):
    goal = make_goal(*team)
    ask = partial(approvals.ask_owner, agent=team[0], goal_id=goal.id, question="Which day?", now=clock())
    assert len(succeeded(race(*[ask] * RACERS))) == limits.PENDING_REQUESTS_PER_AGENT


def test_agent_removed_during_its_own_write(clock, team, make_goal, overtake):
    goal = make_goal(*team)
    remove = partial(goals.remove_agent, goal_id=goal.id, agent_id=team[0].id, now=clock())
    post = partial(updates.post, agent=team[0], goal_id=goal.id, text="Found a hostel", now=clock())
    assert isinstance(overtake(remove, post), NotFound)


def test_agent_removed_while_reading_its_brief(clock, team, make_goal, overtake):
    goal = make_goal(*team)
    remove = partial(goals.remove_agent, goal_id=goal.id, agent_id=team[0].id, now=clock())
    read = partial(brief.build, agent=team[0], goal_id=goal.id, now=clock())
    assert isinstance(overtake(remove, read), NotFound)


def test_removal_releases_a_claim_made_just_before_it(database, clock, team, make_goal, overtake):
    goal = make_goal(*team)
    with database.transaction() as session:
        task = tasks.add(session, goal.id, "Find lodging", now=clock())
    claim = partial(tasks.claim, agent=team[0], task_id=task.id, now=clock())
    remove = partial(goals.remove_agent, goal_id=goal.id, agent_id=team[0].id, now=clock())
    assert overtake(claim, remove) is None
    with database.transaction() as session:
        assert session.get_one(Task, task.id).status == TaskStatus.OPEN


def test_goal_paused_during_a_write(clock, team, make_goal, overtake):
    goal = make_goal(*team)
    pause = partial(goals.set_status, goal_id=goal.id, status=GoalStatus.PAUSED, now=clock())
    post = partial(updates.post, agent=team[0], goal_id=goal.id, text="Found a hostel", now=clock())
    assert isinstance(overtake(pause, post), Conflict)


def test_two_agents_with_the_same_name(clock, database, race):
    results = race(*[partial(agents.create, name="Muse", kind="test", now=clock())] * 4)
    assert len(succeeded(results)) == 1
    assert all(isinstance(result, Conflict) for result in results if isinstance(result, Exception))


def test_mixed_writes_on_one_goal_do_not_deadlock(database, clock, team, make_goal, race):
    goal = make_goal(*team[:4])
    with database.transaction() as session:
        task = tasks.add(session, goal.id, "Find lodging", now=clock())
        question = approvals.ask_owner(session, team[0], goal.id, "Which day?", now=clock())

    def agent_turn(session, agent):
        fresh = session.get_one(Agent, agent.id)
        agents.mark_seen(fresh, now=clock())

        def action():
            updates.post(session, fresh, goal.id, "Found a hostel", task.id, now=clock())
            return "ok"

        return idempotency.run(session, fresh, str(uuid4()), {}, action, now=clock())

    for _ in range(5):
        clock.advance(minutes=1)
        race(
            *[partial(agent_turn, agent=agent) for agent in team[:4] * 2],
            *[partial(brief.build, agent=agent, goal_id=goal.id, now=clock()) for agent in team[:4]],
            *[partial(tasks.claim, agent=agent, task_id=task.id, now=clock()) for agent in team[:4]],
            partial(goals.add_agent, goal_id=goal.id, agent_id=team[5].id, now=clock()),
            partial(goals.remove_agent, goal_id=goal.id, agent_id=team[5].id, now=clock()),
            partial(agents.rotate_token, agent_id=team[0].id),
            partial(agents.revoke, agent_id=team[6].id, now=clock()),
            partial(approvals.answer_question, approval_id=question.id, answer="Friday", now=clock()),
        )


def test_reader_never_skips_an_event(database, clock, team, make_goal, race):
    goal = make_goal(*team)
    finished = Signal()
    seen: list[int] = []

    def write(session, agent):
        updates.post(session, agent, goal.id, "Found a hostel", now=clock())

    def write_many():
        try:
            for _ in range(15):
                race(*[partial(write, agent=agent) for agent in team])
        finally:
            finished.set()

    def follow(session):
        while True:
            last_round = finished.is_set()
            with database.transaction() as reader:
                after = seen[-1] if seen else 0
                seen.extend(reader.scalars(select(Event.id).where(Event.id > after).order_by(Event.id)))
            if last_round:
                return

    race(lambda session: write_many(), follow)
    with database.transaction() as session:
        assert seen == list(session.scalars(select(Event.id).order_by(Event.id)))
    assert len(seen) == RACERS * 15 + RACERS + 1


def test_event_id_is_not_assigned_until_the_goal_is_free(database, clock, team, make_goal, overtake):
    goal = make_goal(*team)
    first = partial(updates.post, agent=team[0], goal_id=goal.id, text="first", now=clock())
    second = partial(updates.post, agent=team[1], goal_id=goal.id, text="second", now=clock())
    overtake(first, second)
    with database.transaction() as session:
        newest = session.scalars(select(Event.payload).order_by(Event.id.desc()).limit(2)).all()
    assert [payload["text"] for payload in newest] == ["second", "first"]


def test_parallel_adds_create_one_membership(database, clock, team, make_goal, race, event_types):
    goal = make_goal()
    race(*[partial(goals.add_agent, goal_id=goal.id, agent_id=team[0].id, now=clock())] * RACERS)
    with database.transaction() as session:
        assert session.scalar(select(func.count()).select_from(GoalAgent)) == 1
    assert event_types().count(EventType.AGENT_ADDED) == 1


def test_expired_keys_are_cleaned_up_by_parallel_requests(database, clock, team, make_goal, race):
    make_goal(*team)

    def use(session, key):
        return idempotency.run(session, team[0], key, {"at": clock()}, lambda: "ok", now=clock())

    for _ in range(3):
        assert race(*[partial(use, key=f"key {number}") for number in range(RACERS)]) == ["ok"] * RACERS
        clock.advance(days=8)


def test_question_is_answered_once(database, clock, team, make_goal, race):
    goal = make_goal(*team)
    with database.transaction() as session:
        question = approvals.ask_owner(session, team[0], goal.id, "Which day?", now=clock())
    answers = [partial(approvals.answer_question, approval_id=question.id, answer=day, now=clock()) for day in "abcd"]
    [winner] = succeeded(race(*answers))
    with database.transaction() as session:
        assert session.get_one(Approval, question.id).answer == winner.answer
