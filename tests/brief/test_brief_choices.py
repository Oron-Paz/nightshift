from nightshift import limits
from nightshift.brief import TARGET_TOKENS
from nightshift.brief.text import estimate_tokens
from nightshift.services import approvals
from nightshift.services.approvals import Choice

CHOICES = [
    Choice("Monterey", "$349 all in", "Shortest drive.", "https://example.com/inn", True),
    Choice("Yosemite", "$356", "Bigger scenery."),
]


def offer(office, summary="Where to go", choices=CHOICES):
    office.do(approvals.propose_decision, office.grok, office.goal_id, summary, "Cheap.", choices)
    return office.request(summary)


def test_pending_choices_are_listed(office, section):
    offer(office)
    waiting = section(office.read(office.muse), "Waiting for the owner")
    assert "«Where to go» Options: «Monterey, $349 all in», «Yosemite, $356»" in waiting


def test_the_pick_reaches_every_agent(office, section):
    office.do(approvals.resolve_decision, offer(office), approve=True, pick=0)
    text = office.read(office.muse)
    approved = section(text, "Approved decisions")
    assert "The pick: «Monterey, $349 all in» «https://example.com/inn»" in approved
    assert "the owner picked «Monterey» for «Where to go»" in text


def test_turning_every_choice_down_says_which_and_why(office, section):
    office.do(approvals.resolve_decision, offer(office), approve=False, note="Too far.")
    answered = section(office.read(office.grok), "Recently answered by the owner")
    assert "The owner wanted none of «Monterey», «Yosemite»" in answered
    assert "Too far." in answered


def test_the_longest_picks_are_never_cut_and_links_give_way(office):
    choices = [
        Choice(
            f"Cabin {number} by the lake with a very quiet garden".ljust(limits.CHOICE_NAME, "n"),
            "$349 all in with the cleaning included".ljust(limits.CHOICE_FACT, "d"),
            "Shortest drive.",
            "https://example.com/" + "7" * (limits.CHOICE_LINK - 20),
            number == 0,
        )
        for number in range(limits.MOST_CHOICES)
    ]
    for number in range(8):
        office.do(approvals.resolve_decision, offer(office, f"Decision {number}", choices), approve=True, pick=1)
    text = office.read(office.muse)
    assert text.count(f"«{choices[1].name}, {choices[1].fact}»") == 8
    assert "https://" not in text
    assert estimate_tokens(text) <= TARGET_TOKENS
