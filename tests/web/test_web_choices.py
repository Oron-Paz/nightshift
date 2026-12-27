import pytest

from nightshift import limits
from nightshift.models import Approval, Decision, DecisionStatus
from nightshift.services import approvals
from nightshift.services.approvals import Choice

CHOICES = [
    Choice("Monterey <b>", "$349 all in", "Shortest drive.", "https://www.example.com/inn", True),
    Choice("Yosemite", "$356", "Bigger scenery."),
]


@pytest.fixture
def offer(database, clock, make_agent, make_goal):
    muse, _ = make_agent("Muse")
    goal = make_goal(muse)

    def make(rationale="It leaves $50 spare.", choices=CHOICES) -> Approval:
        clock.advance(seconds=1)
        with database.transaction() as session:
            approvals.propose_decision(session, muse, goal.id, "Where to go", rationale, choices, now=clock())
            return approvals.list_pending(session, goal.id)[-1]

    return make


def decision_of(database, approval) -> Decision:
    with database.transaction() as session:
        return session.get_one(Decision, approval.decision_id)


@pytest.mark.parametrize("back", ["home", "goal"])
def test_one_tap_picks_an_option(owner, database, offer, back):
    approval = offer()
    tasks = f"/goals/{approval.goal_id}/tasks"
    page = owner.get("/" if back == "home" else tasks).text
    assert "Monterey &lt;b&gt;" in page and "$349 all in" in page and "Shortest drive." in page
    assert page.count("Recommended") == 1
    assert 'href="https://www.example.com/inn" target="_blank" rel="noopener noreferrer nofollow">example.com<' in page
    response = owner.post(f"/approvals/{approval.id}/pick", {"pick": 1, "back": back}, follow_redirects=False)
    assert response.headers["location"] == ("/" if back == "home" else tasks)
    decision = decision_of(database, approval)
    assert (decision.status, decision.picked) == (DecisionStatus.APPROVED, 1)
    assert "Picked <bdi>Yosemite</bdi>, $356," in owner.get(tasks).text
    chat = owner.get(f"/goals/{approval.goal_id}/chat").text
    assert 'picked <q dir="auto">Yosemite</q>' in chat
    assert "Picked <bdi>Yosemite</bdi>" in chat


def test_none_of_these_takes_an_optional_note(owner, database, offer):
    first, second = offer(), offer()
    owner.get("/")
    owner.post(f"/approvals/{first.id}/decision", {"verdict": "reject"})
    owner.post(f"/approvals/{second.id}/decision", {"verdict": "reject", "note": "Closer to home."})
    assert decision_of(database, first).status == decision_of(database, second).status == DecisionStatus.REJECTED
    assert "Closer to home." in owner.get(f"/goals/{second.goal_id}/chat").text


@pytest.mark.parametrize("path, data", [("pick", {"pick": 2}), ("pick", {"pick": -1}), ("decision", {})])
def test_only_an_offered_option_can_be_picked(owner, database, offer, path, data):
    approval = offer()
    owner.get("/")
    response = owner.post(f"/approvals/{approval.id}/{path}", {"verdict": "approve", **data})
    assert response.status_code == 422
    assert "Pick one of the options shown." in response.text
    assert decision_of(database, approval).status == DecisionStatus.PROPOSED


def test_picking_twice_says_so(owner, offer):
    approval = offer()
    owner.get("/")
    owner.post(f"/approvals/{approval.id}/pick", {"pick": 0})
    response = owner.post(f"/approvals/{approval.id}/pick", {"pick": 1})
    assert response.status_code == 409
    assert "That was already approved." in response.text


def test_a_plain_proposal_has_nothing_to_pick(owner, offer):
    approval = offer(choices=None)
    assert 'value="approve"' in owner.get("/").text
    assert owner.post(f"/approvals/{approval.id}/pick", {"pick": 0}).status_code == 422


def test_only_a_long_reason_is_folded(owner, offer):
    short, long = offer("Cheap."), offer("Compared with:\n" + "- Another place\n" * 9)
    page = owner.get("/").text
    assert f'id="why-{short.id}"' not in page
    assert f'id="why-{long.id}"' in page
    assert page.count("Another place") == 9


def test_limits_on_choices_fit_a_card():
    assert limits.MOST_CHOICES * (limits.CHOICE_NAME + limits.CHOICE_FACT) <= limits.OPTIONS_COUNT * limits.OPTION
