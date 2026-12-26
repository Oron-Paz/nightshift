from datetime import datetime

from nightshift.brief.state import State, gave_up
from nightshift.models import ApprovalStatus, GoalStatus

FINISH = "call finish_task with the result itself, key facts first"
REJECTED = (
    'The owner rejected a proposal and nobody has followed up. Read the reason under "Recently answered by the owner", '
    "then propose a better option with propose_decision, or add a task to find one."
)


def suggest(state: State) -> str:
    goal, tasks, requests = state.goal, state.tasks, state.requests
    if goal.status != GoalStatus.ACTIVE:
        return f"This goal is {goal.status}. Don't work on it. Stop here."

    late = goal.deadline is not None and state.now >= goal.deadline
    if tasks.mine:
        hurry = " The deadline has passed, so finish with what you have." if late else ""
        return (
            f"Continue your task {tasks.mine[0].id}, then {FINISH}.{hurry} "
            "If you can't finish it, release it and say what's left, so another agent can."
        )

    rejected_agents = _unaddressed_rejections(state)
    if state.agent.id in rejected_agents:
        return REJECTED

    unfinished = bool(tasks.claimable) or tasks.total == 0
    if goal.deadline and late and unfinished:
        if _asked_since(state, goal.deadline, pending=True):
            return "The deadline has passed and the owner has been asked about it. Stop here until they answer."
        if not _asked_since(state, goal.deadline, pending=False):
            return "The deadline has passed with work unfinished. Use ask_owner to ask whether to continue, then stop."

    if tasks.claimable:
        task = tasks.claimable[0]
        if task.claimed_by == state.agent.id:
            return f"Your claim on task {task.id} expired. Claim it again with claim_task, do the work, then {FINISH}."
        if gave_up(tasks.notes.get(task.id), state.agent):
            return (
                "You already gave up every open task. Claim one again only if something has changed since, "
                "such as an answer from the owner. Otherwise stop here."
            )
        return f"Claim task {task.id} with claim_task, do the work, then {FINISH}."
    if tasks.total == 0:
        return "There are no tasks yet. Break the goal into a few small tasks with add_task, then claim one."
    if rejected_agents:
        return REJECTED
    if tasks.others:
        return "Other agents hold the remaining tasks. Add a task only if something is missing. Otherwise stop here."
    if requests.pending:
        return "Everything left is waiting for the owner. Stop here and check again next time you wake up."
    if not tasks.finished:
        return (
            "The owner cancelled every task. Add a new one only if the goal clearly still needs it. "
            "Otherwise use ask_owner to ask what they want instead."
        )
    if _asked_since(state, tasks.finished[0].created_at, pending=False, by_answer=True):
        return (
            "All tasks are finished and the owner has answered a question since. If the answer asks for more, "
            "add a task for it. If it says the goal is complete, stop here."
        )
    return (
        "All tasks are finished. Compare the results with the definition of done. "
        "If something is missing, add a task. If not, use ask_owner to ask whether the goal is complete."
    )


def _unaddressed_rejections(state: State) -> set[object]:
    followed_up = max(filter(None, [state.requests.last_proposed, state.tasks.last_added]), default=None)
    return {
        request.requested_by
        for request in state.requests.answered
        if request.status == ApprovalStatus.REJECTED
        and request.resolved_at
        and (followed_up is None or request.resolved_at >= followed_up)
    }


def _asked_since(state: State, since: datetime, *, pending: bool, by_answer: bool = False) -> bool:
    requests = state.requests.pending if pending else state.requests.answered
    questions = [request for request in requests if request.decision_id is None]
    times = [question.resolved_at if by_answer else question.created_at for question in questions]
    return any(time is not None and time >= since for time in times)
