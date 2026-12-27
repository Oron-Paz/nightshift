from dataclasses import replace

import pytest

from nightshift import limits
from nightshift.errors import Invalid
from nightshift.models import DecisionPolicy, DecisionStatus
from nightshift.services import approvals
from nightshift.services.approvals import Choice

GOOD = Choice("Monterey", "$349", "Shortest drive.", "https://example.com/a?b=1#c", True)
OTHER = Choice("Yosemite", "$356", "Bigger scenery.")


@pytest.fixture
def propose(database, clock, make_agent, make_goal):
    muse, _ = make_agent("Muse")

    def run(choices, **goal):
        goal_id = make_goal(muse, **goal).id
        with database.transaction() as session:
            return approvals.propose_decision(session, muse, goal_id, "Where to go", "Cheap", choices, now=clock())

    return run


@pytest.mark.parametrize(
    ("choices", "reason"),
    [
        ([GOOD], "2 to 4"),
        ([GOOD, *(replace(OTHER, name=str(n)) for n in range(4))], "2 to 4"),
        ([GOOD, replace(OTHER, name="MONTEREY ")], "different name"),
        ([replace(GOOD, recommended=False), OTHER], "exactly one"),
        ([GOOD, replace(OTHER, recommended=True)], "exactly one"),
        ([GOOD, replace(OTHER, name="x" * (limits.CHOICE_NAME + 1))], "name is 61"),
        ([GOOD, replace(OTHER, fact="")], "fact can't be empty"),
        ([GOOD, replace(OTHER, why="x" * (limits.CHOICE_WHY + 1))], "why is 121"),
        ([GOOD, replace(OTHER, link="https://example.com/" + "x" * limits.CHOICE_LINK)], "link is"),
    ],
)
def test_choices_that_do_not_fit_are_refused(propose, choices, reason):
    with pytest.raises(Invalid, match=reason):
        propose(choices)


@pytest.mark.parametrize(
    "link",
    [
        "http://example.com",
        "javascript:alert(1)",
        "//example.com",
        "https://bank.com@evil.com/",
        "https://evil.com\\@bank.com/",
        "https://localhost/",
        "https://ex\u0430mple.com/",
        'https://example.com/" onclick="x',
        "https://[::1/",
    ],
)
def test_links_that_could_mislead_are_refused(propose, link):
    with pytest.raises(Invalid, match="https://"):
        propose([GOOD, replace(OTHER, link=link)])


def test_text_is_kept_on_one_line(propose):
    decision = propose([GOOD, replace(OTHER, name=" Morro\n\n Bay ")])
    assert decision.choices[1]["name"] == "Morro Bay"


def test_auto_policy_takes_the_recommended_choice(propose):
    decision = propose([OTHER, GOOD], decision_policy=DecisionPolicy.AUTO)
    assert decision.status == DecisionStatus.APPROVED
    assert decision.pick["name"] == "Monterey"
