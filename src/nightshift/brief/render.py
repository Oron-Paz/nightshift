from dataclasses import dataclass

from nightshift import limits
from nightshift.brief.lines import Lines
from nightshift.brief.next_step import suggest
from nightshift.brief.state import MAX_LISTED, State
from nightshift.brief.text import ago, estimate_tokens, owner_lines, span
from nightshift.clock import format_time
from nightshift.models import DecisionPolicy, GoalStatus
from nightshift.quoting import UNTRUSTED_NOTICE, one_line

TARGET_TOKENS = 1500
DETAIL_LEVELS = (1, 0.5, 0.25)
FAIR_SHARE = 3
WHEN_DONE = (
    "While you work, call show_progress so the owner can follow along. "
    "When nothing is left for you to do, call wait_for_news. It tells you when something is new."
)


@dataclass
class Section:
    title: str
    items: list[str]
    total: int
    empty: str = "None."
    hidden: str = "older not shown"
    footnote: str = ""
    shown: int = 0

    def render(self) -> str:
        lines = [f"## {self.title}", *(f"- {item}" for item in self.items[: self.shown])]
        if self.total > self.shown:
            lines.append(f"({self.total - self.shown} {self.hidden})")
        if self.footnote:
            lines.append(self.footnote)
        if len(lines) == 1:
            lines.append(self.empty)
        return "\n".join(lines)


def render(state: State) -> str:
    text = ""
    for detail in DETAIL_LEVELS:
        text = _render(state, Lines(state, detail))
        if estimate_tokens(text) <= TARGET_TOKENS:
            break
    return text


def _render(state: State, lines: Lines) -> str:
    tasks, requests = state.tasks, state.requests
    approved = Section(
        "Approved decisions",
        [lines.approved(decision, approval) for decision, approval in requests.approved],
        len(requests.approved),
        empty="None yet.",
    )
    library = Section(
        "Guides and shared memory",
        list(map(lines.note, state.notes)),
        len(state.notes),
        hidden="more, call read_notes to list them",
        footnote="Before you start work, call read_notes with the note_id of any that fit it." if state.notes else "",
    )
    finished = Section("Finished tasks", list(map(lines.finished, tasks.finished)), tasks.finished_count, "None yet.")
    changes = Section(
        "What changed since you last looked",
        list(map(lines.change, state.changes.news)),
        state.changes.news_count,
        empty="Nothing new.",
        footnote=lines.routine(),
    )
    mine = Section(
        "Tasks you hold", list(map(lines.mine, tasks.mine[:MAX_LISTED])), len(tasks.mine), hidden="more not shown"
    )
    claimable = Section(
        "Open tasks you could claim",
        list(map(lines.open, tasks.claimable[:MAX_LISTED])),
        len(tasks.claimable),
        hidden="more not shown",
    )
    others = Section(
        "What other agents are working on",
        list(map(lines.held, tasks.others[:MAX_LISTED])),
        len(tasks.others),
        empty="Nothing right now.",
        hidden="more not shown",
    )
    pending = Section(
        "Waiting for the owner", list(map(lines.pending, requests.pending)), len(requests.pending), "Nothing."
    )
    answered = Section(
        "Recently answered by the owner",
        list(map(lines.answered, requests.answered)),
        requests.answered_count,
        "Nothing.",
    )
    sections = [approved, library, finished, changes, mine, claimable, others, pending, answered]
    header, footer = _header(state), f"## Suggested next step\n{suggest(state)}"

    if state.goal.status == GoalStatus.ACTIVE:
        footer += f"\n{WHEN_DONE}"

    def compose() -> str:
        return "\n\n".join([header, *(section.render() for section in sections), footer])

    for section in (approved, pending):
        section.shown = len(section.items)
    for section in (changes, mine, claimable):
        section.shown = min(1, len(section.items))
    current_work = [answered, library, mine, claimable, others]
    budget = TARGET_TOKENS - estimate_tokens(compose())
    budget = _fill([*current_work, changes, finished], budget, up_to=FAIR_SHARE)
    budget = _fill([changes, finished], budget)
    _fill(current_work, budget)
    return compose()


def _fill(sections: list[Section], budget: float, *, up_to: int = MAX_LISTED) -> float:
    growing = sections
    while growing:
        still_growing = []
        for section in growing:
            if section.shown >= min(up_to, len(section.items)):
                continue
            cost = estimate_tokens(f"- {section.items[section.shown]}\n")
            if cost <= budget:
                section.shown += 1
                budget -= cost
                still_growing.append(section)
        growing = still_growing
    return budget


def _header(state: State) -> str:
    goal = state.goal
    status = goal.status if goal.status == GoalStatus.ACTIVE else f"{goal.status}. Don't work on this goal."
    policy = "need the owner's approval"
    if goal.decision_policy == DecisionPolicy.AUTO:
        policy = f"approved automatically until {limits.AUTO_APPROVED_DECISIONS_PER_GOAL} are approved, then {policy}"
    return "\n".join(
        [
            f"You are {one_line(state.agent.name)}. Time now: {format_time(state.now)}.",
            UNTRUSTED_NOTICE,
            "",
            f"# Goal: {one_line(goal.title)}",
            f"goal_id: {goal.id}",
            f"Status: {status}",
            f"Definition of done: {owner_lines(goal.definition_of_done)}",
            f"Constraints: {owner_lines(goal.constraints) or 'none'}",
            f"Deadline: {_deadline(state)}",
            f"Decisions: {policy}",
        ]
    )


def _deadline(state: State) -> str:
    deadline = state.goal.deadline
    if deadline is None:
        return "none"
    left = f"in {span(deadline - state.now)}" if deadline > state.now else f"passed {ago(deadline, state.now)}"
    return f"{format_time(deadline)} ({left})"
