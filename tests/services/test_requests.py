from datetime import UTC, datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select

from nightshift.errors import Conflict, Invalid, NightshiftError
from nightshift.models import ActorType, DecisionPolicy, DecisionStatus, Event, EventType, Goal, IdempotencyRecord, Task
from nightshift.services import agents, approvals, goals, idempotency, tasks, updates, validation

ODD_TEXTS = ["a\x00b", "a\ud800b", "\udfff", "a\u202eb", "\U0001f468\u200d\U0001f469", "\uffff", "\x1b[0m"]


@pytest.fixture
def muse(make_agent):
    return make_agent("Muse")[0]


@pytest.fixture
def goal(muse, make_goal):
    return make_goal(muse)


@pytest.fixture
def run_once(database, clock, muse):
    def run(action, key="key", request=None):
        with database.transaction() as session:
            return idempotency.run(session, muse, key, request or {}, lambda: action(session), now=clock())

    return run


def test_replay_returns_the_first_response(run_once):
    assert run_once(lambda session: "first") == "first"
    assert run_once(lambda session: "second") == "first"
    assert run_once(lambda session: "second", key="other key") == "second"


def test_keys_belong_to_one_agent(database, clock, make_agent, run_once):
    grok, _ = make_agent("Grok")
    run_once(lambda session: "from Muse")
    with database.transaction() as session:
        assert idempotency.run(session, grok, "key", {}, lambda: "from Grok", now=clock()) == "from Grok"


def test_key_reused_for_a_different_request(run_once):
    run_once(lambda session: "ok", request={"text": "a"})
    with pytest.raises(Conflict, match="different request"):
        run_once(lambda session: "ok", request={"text": "b"})


def test_key_expires_after_seven_days(clock, run_once):
    run_once(lambda session: "first")
    clock.advance(days=7)
    assert run_once(lambda session: "second") == "first"
    clock.advance(microseconds=1)
    assert run_once(lambda session: "second", request={"text": "changed"}) == "second"


def test_failed_attempt_can_be_retried(database, clock, goal, run_once):
    def fail(session):
        tasks.add(session, goal.id, "Find lodging", now=clock())
        raise Conflict("Not now.")

    with pytest.raises(Conflict):
        run_once(fail)
    assert run_once(lambda session: "ok") == "ok"
    with database.transaction() as session:
        assert session.scalar(select(func.count()).select_from(Task)) == 0
        assert session.scalar(select(func.count()).select_from(IdempotencyRecord)) == 1


@pytest.mark.parametrize("key", ["", "  ", "\x00", "k" * 101])
def test_unusable_key(run_once, key):
    with pytest.raises(Invalid, match="idempotency_key"):
        run_once(lambda session: "ok", key=key)


def test_pending_limit_is_per_agent_and_frees_up(database, clock, muse, make_agent, make_goal):
    grok, _ = make_agent("Grok")
    goal = make_goal(muse, grok)
    with database.transaction() as session:
        questions = [approvals.ask_owner(session, muse, goal.id, f"Question {n}", now=clock()) for n in range(2)]
        approvals.propose_decision(session, muse, goal.id, "Train", "Cheap", now=clock())
        with pytest.raises(Conflict, match="already have 3 requests"):
            approvals.ask_owner(session, muse, goal.id, "One more", now=clock())
        with pytest.raises(Conflict, match="already have 3 requests"):
            approvals.propose_decision(session, muse, goal.id, "Bus", "Cheaper", now=clock())
        approvals.ask_owner(session, grok, goal.id, "Mine", now=clock())
        approvals.answer_question(session, questions[0].id, "Yes", now=clock())
        approvals.ask_owner(session, muse, goal.id, "One more", now=clock())


def test_auto_policy_approves_without_the_owner(database, clock, muse, make_goal):
    goal = make_goal(muse, decision_policy=DecisionPolicy.AUTO)
    with database.transaction() as session:
        decision = approvals.propose_decision(session, muse, goal.id, "Train", "Cheap", now=clock())
    assert (decision.status, decision.resolved_at) == (DecisionStatus.APPROVED, clock())
    with database.transaction() as session:
        assert approvals.list_pending(session) == []
        events = session.execute(select(Event.type, Event.actor_type).order_by(Event.id.desc()).limit(2)).all()
    assert [tuple(event) for event in events] == [
        (EventType.DECISION_APPROVED, ActorType.SYSTEM),
        (EventType.DECISION_PROPOSED, ActorType.AGENT),
    ]


def test_requests_are_resolved_once_and_in_the_right_way(database, clock, muse, goal):
    with database.transaction() as session:
        question = approvals.ask_owner(session, muse, goal.id, "Which day?", now=clock())
        approvals.propose_decision(session, muse, goal.id, "Train", "Cheap", now=clock())
        [decision] = [approval for approval in approvals.list_pending(session) if approval.decision_id]
        with pytest.raises(Invalid, match="Answer it instead"):
            approvals.resolve_decision(session, question.id, approve=True, now=clock())
        with pytest.raises(Invalid, match="Approve or reject it instead"):
            approvals.answer_question(session, decision.id, "Yes", now=clock())
        approvals.answer_question(session, question.id, "Friday", now=clock())
        approvals.resolve_decision(session, decision.id, approve=False, note="Too slow", now=clock())
        with pytest.raises(Conflict, match="already answered"):
            approvals.answer_question(session, question.id, "Monday", now=clock())
        with pytest.raises(Conflict, match="already rejected"):
            approvals.resolve_decision(session, decision.id, approve=True, now=clock())


@pytest.mark.parametrize("value", ["", " \n\t", "\x00", "\x00 \x00", "\u2003\u00a0"])
def test_blank_text_is_refused(value):
    with pytest.raises(Invalid, match="can't be empty"):
        validation.text(value, "Title", 10)


def test_limit_applies_after_trimming():
    assert validation.text(f"  {'a' * 10}\x00  ", "Title", 10) == "a" * 10
    with pytest.raises(Invalid, match="11 characters. The limit is 10"):
        validation.text("a" * 11, "Title", 10)


@pytest.mark.parametrize("odd", ODD_TEXTS, ids=ascii)
def test_odd_unicode_reaches_the_database_safely(database, clock, muse, goal, run_once, odd):
    def write(session):
        task = tasks.add(session, goal.id, odd, odd, agent=muse, now=clock())
        updates.post(session, muse, goal.id, odd, task.id, now=clock())
        approvals.propose_decision(session, muse, goal.id, odd, odd, now=clock())
        approvals.ask_owner(session, muse, goal.id, odd, [odd], now=clock())
        tasks.claim(session, muse, task.id, now=clock())
        return tasks.finish(session, muse, task.id, "done", odd, now=clock()).title

    first = run_once(write, key=odd, request={"text": odd})
    assert run_once(write, key=odd, request={"text": odd}) == first


def test_odd_token_is_just_wrong(database, clock):
    with database.transaction() as session:
        assert agents.authenticate(session, "ns_\ud800\x00", now=clock()) is None


def test_duplicate_agent_name_keeps_the_transaction_usable(database, clock, muse):
    with database.transaction() as session:
        with pytest.raises(NightshiftError, match="already exists"):
            agents.create(session, " Muse ", "test", now=clock())
        agents.create(session, "Grok", "test", now=clock())
    with database.transaction() as session:
        assert [agent.name for agent in agents.list_all(session)] == ["Grok", "Muse"]


def test_deadline_without_a_timezone_is_utc(database, clock, muse, make_goal):
    goal = make_goal(muse, deadline=datetime(2026, 2, 1, 12))
    with database.transaction() as session:
        assert session.get_one(Goal, goal.id).deadline == datetime(2026, 2, 1, 12, tzinfo=UTC)


def test_same_deadline_in_another_timezone_is_not_a_change(database, clock, muse, make_goal, last_event):
    goal = make_goal(muse, deadline=datetime(2026, 2, 1, 12, tzinfo=UTC))
    before = last_event()
    with database.transaction() as session:
        goals.update(
            session,
            goal.id,
            title=goal.title,
            definition_of_done=goal.definition_of_done,
            constraints=goal.constraints,
            deadline=datetime(2026, 2, 1, 14, tzinfo=timezone(timedelta(hours=2))),
            decision_policy=DecisionPolicy.OWNER,
            now=clock(),
        )
    assert last_event() == before
