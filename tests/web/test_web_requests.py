import pytest

from nightshift import limits
from nightshift.models import Approval
from nightshift.services import approvals


@pytest.fixture
def ask(database, clock, make_agent, make_goal):
    muse, _ = make_agent("Muse")
    goal = make_goal(muse)

    def make(*args) -> Approval:
        with database.transaction() as session:
            return approvals.ask_owner(session, muse, goal.id, *args, now=clock())

    return make


def answer_of(database, approval: Approval) -> str | None:
    with database.transaction() as session:
        return session.get_one(Approval, approval.id).answer


def test_answer_by_tapping_an_option(owner, database, ask):
    approval = ask("Which week?", ["First", "Second & third"])
    assert 'value="Second &amp; third"' in owner.get("/").text
    owner.post(f"/approvals/{approval.id}/answer", {"choice": "Second & third", "typed": "half a thou"})
    assert answer_of(database, approval) == "Second & third"


def test_answer_by_typing_from_the_goal_page(owner, database, ask):
    approval = ask("Which week?")
    response = owner.post(f"/approvals/{approval.id}/answer", {"typed": "Any", "back": "goal"}, follow_redirects=False)
    assert response.headers["location"] == f"/goals/{approval.goal_id}/tasks"
    assert answer_of(database, approval) == "Any"


@pytest.mark.parametrize("back", ["home", "goal"])
def test_a_refused_answer_keeps_what_was_typed(owner, ask, back):
    typed = "y" * (limits.ANSWER + 1)
    approval = ask("Which week?")
    response = owner.post(f"/approvals/{approval.id}/answer", {"typed": typed, "back": back})
    assert response.status_code == 422
    assert typed in response.text
    assert response.text.count(f"The limit is {limits.ANSWER}") == 1


def test_own_words_are_tucked_away_until_needed(owner, ask):
    approval = ask("Which week?", ["First", "Second"])
    box = f'<details class="more" id="own-{approval.id}" '
    assert f"{box}>" in owner.get("/").text
    refused = owner.post(f"/approvals/{approval.id}/answer", {"typed": "y" * (limits.ANSWER + 1)})
    assert f"{box}open>" in refused.text


def test_requests_say_an_agent_wrote_them(owner, ask):
    approval = ask("Which week?")
    for path in ("/", f"/goals/{approval.goal_id}/tasks"):
        assert "<bdi>Muse</bdi> (agent) has a question" in owner.get(path).text


@pytest.mark.parametrize("back", ["home", "goal"])
def test_answering_twice_says_so(owner, ask, back):
    approval = ask("Which week?")
    owner.post(f"/approvals/{approval.id}/answer", {"typed": "First"})
    response = owner.post(f"/approvals/{approval.id}/answer", {"typed": "Second", "back": back})
    assert response.status_code == 409
    assert response.text.count("That was already answered.") == 1


def test_reject_a_decision_with_a_note(owner, database, clock, make_agent, make_goal):
    muse, _ = make_agent("Muse")
    goal = make_goal(muse)
    with database.transaction() as session:
        approvals.propose_decision(session, muse, goal.id, "Fly there", "Fast.", now=clock())
        approval = approvals.list_pending(session, goal.id)[0]
    page = owner.post(
        f"/approvals/{approval.id}/decision", {"verdict": "reject", "note": "Too dear.", "back": "goal"}
    ).text
    assert "Decision rejected." in page
    assert "Too dear." in owner.get(f"/goals/{goal.id}/chat").text
