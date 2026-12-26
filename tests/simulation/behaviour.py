from contextlib import suppress
from random import Random

from .reading import Brief, ListedTask, goal_ids, is_brief, read_brief
from .toolbox import Refused, Toolbox

LODGING = {"Cedar Cabin": 190, "Lakeside Motel": 150, "Pine Hostel": 95}
ACTIVITIES_QUESTION = "Which activities do you prefer?"
ACTIVITIES = ["hiking", "museums", "kayaking"]
COMPLETE_QUESTION = "Is the goal complete?"
NEEDS_LODGING = "Needs the approved lodging."


async def wake_up(tools: Toolbox, rng: Random, *, wordiness: int) -> None:
    text = await tools.call("get_brief")
    briefs = [text] if is_brief(text) else [await tools.call("get_brief", goal_id=id) for id in goal_ids(text)]
    for brief in map(read_brief, briefs):
        with suppress(Refused):
            await _do_one_useful_thing(tools, rng, brief, wordiness)


async def _do_one_useful_thing(tools: Toolbox, rng: Random, brief: Brief, wordiness: int) -> None:
    goal_id = brief.goal_id
    if brief.status != "active":
        return
    if not brief.has_tasks:
        await _plan(tools, goal_id, brief)
        brief = await _look(tools, goal_id)
    if _lodging_was_rejected(brief):
        await _propose_lodging(tools, goal_id, brief)
        return
    if brief.held:
        await _work(tools, rng, goal_id, brief, brief.held[0], wordiness)
        return
    ready = [task for task in brief.claimable if not _is_blocked(task, brief)]
    if ready:
        task = rng.choice(ready)
        await tools.call("claim_task", task_id=task.id)
        await _work(tools, rng, goal_id, brief, task, wordiness)
    elif not (brief.claimable or brief.waiting or brief.being_worked_on or _mentions(brief.answered, "complete")):
        await tools.call("ask_owner", goal_id=goal_id, question=COMPLETE_QUESTION, options=["yes", "no"])


async def _look(tools: Toolbox, goal_id: str) -> Brief:
    return read_brief(await tools.call("get_brief", goal_id=goal_id))


async def _plan(tools: Toolbox, goal_id: str, brief: Brief) -> None:
    topics = brief.definition_of_done.partition("covering ")[2].rstrip(".").split(", ")
    for topic in topics:
        details = "" if topic in ("lodging", "activities") else NEEDS_LODGING
        await tools.call("add_task", goal_id=goal_id, title=f"Plan the {topic}", details=details)


async def _work(tools: Toolbox, rng: Random, goal_id: str, brief: Brief, task: ListedTask, wordiness: int) -> None:
    topic = task.title.removeprefix("Plan the ")
    padding = " Notes: " + "prices checked, links saved. " * wordiness if wordiness else ""
    for number in range(rng.randint(0, 2 + wordiness // 20)):
        text = f"Finding {number + 1} on {topic}.{padding}"
        await tools.call("post_update", goal_id=goal_id, text=text, task_id=task.id)

    if topic == "lodging" and not _mentions(brief.approved + brief.waiting, "Lodging:"):
        await _propose_lodging(tools, goal_id, brief)
    if topic == "activities" and not _mentions(brief.answered, ACTIVITIES_QUESTION):
        if not _mentions(brief.waiting, ACTIVITIES_QUESTION):
            await tools.call("ask_owner", goal_id=goal_id, question=ACTIVITIES_QUESTION, options=ACTIVITIES)
        await tools.call("finish_task", task_id=task.id, outcome="release", result="Waiting for the owner's answer.")
        return

    if topic == "budget":
        for finished in brief.finished_ids:
            await tools.call("get_brief", task_id=finished)

    known = [*brief.approved, *(line for line in brief.answered if ACTIVITIES_QUESTION in line)]
    result = f"The {topic} plan, based on: {'; '.join(known) or 'nothing decided yet'}.{padding}"
    await tools.call("finish_task", task_id=task.id, outcome="done", result=result)


async def _propose_lodging(tools: Toolbox, goal_id: str, brief: Brief) -> None:
    untried = [name for name in LODGING if not _mentions(brief.answered, name)]
    name = untried[0]
    await tools.call(
        "propose_decision",
        goal_id=goal_id,
        summary=f"Lodging: {name} at ${LODGING[name]}",
        rationale="It is the best option that hasn't been turned down.",
    )


def _is_blocked(task: ListedTask, brief: Brief) -> bool:
    if task.title == "Plan the activities":
        return _mentions(brief.waiting, ACTIVITIES_QUESTION)
    return NEEDS_LODGING in task.details and not _mentions(brief.approved, "Lodging:")


def _lodging_was_rejected(brief: Brief) -> bool:
    return _mentions(brief.answered, "Lodging:") and not _mentions(brief.approved + brief.waiting, "Lodging:")


def _mentions(lines: list[str], text: str) -> bool:
    return any(text in line for line in lines)
