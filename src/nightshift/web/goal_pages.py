from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Form, Request, Response
from sqlalchemy.orm import Session

from nightshift.context import AppContext
from nightshift.errors import NightshiftError
from nightshift.models import DecisionPolicy, DecisionStatus, Goal, GoalStatus, Task, TaskStatus
from nightshift.services import activity, agents, approvals, connections, goals, notes, preferences, tasks
from nightshift.web import deadline
from nightshift.web.forms import FormText, Rejected, redirect, rejected
from nightshift.web.templating import render_page

STATUS_NOTICES = {
    GoalStatus.ACTIVE: "Goal resumed. Agents can work on it again.",
    GoalStatus.PAUSED: "Goal paused. Agents can't change it until you resume.",
    GoalStatus.DONE: "Goal marked done.",
    GoalStatus.CANCELLED: "Goal cancelled.",
}


@dataclass(frozen=True)
class TaskGroups:
    held: list[Task]
    open: list[Task]
    done: list[Task]
    cancelled: list[Task]


def goal_page(
    context: AppContext,
    request: Request,
    session: Session,
    goal_id: UUID,
    *,
    live: bool = False,
    rejected: Rejected | None = None,
) -> Response:
    now = context.now()
    goal = goals.get(session, goal_id)
    everyone = agents.list_all(session)
    members = goals.members(session, goal_id)
    names = {agent.id: agent.name for agent in everyone}
    pending = approvals.list_pending(session, goal_id)
    decisions = approvals.list_decisions(session, goal_id)
    return render_page(
        request,
        session,
        "goal_live.html" if live else "goal_tasks.html",
        now=now,
        status_code=rejected.status_code if rejected else 200,
        tab="tasks",
        goal=goal,
        names=names,
        members=members,
        candidates=[agent for agent in everyone if agent not in members and not agent.revoked_at],
        pending=pending,
        decisions_by_id={decision.id: decision for decision in decisions},
        resolved=[decision for decision in decisions if decision.status != DecisionStatus.PROPOSED][::-1],
        doing=activity.lines(session, goal_id, now=now),
        tasks=_group(tasks.list_for_goal(session, goal_id), now),
        rejected=rejected,
        back="goal",
    )


def _group(all_tasks: list[Task], now: datetime) -> TaskGroups:
    return TaskGroups(
        held=[task for task in all_tasks if tasks.is_held(task, now=now)],
        open=[task for task in all_tasks if tasks.is_claimable(task, now=now)],
        done=[task for task in all_tasks if task.status == TaskStatus.DONE][::-1],
        cancelled=[task for task in all_tasks if task.status == TaskStatus.CANCELLED],
    )


def _set_members(session: Session, goal_id: UUID, wanted: set[UUID], *, now: datetime) -> None:
    current = {agent.id for agent in goals.members(session, goal_id)}
    for agent_id in sorted(current - wanted):
        goals.remove_agent(session, goal_id, agent_id, now=now)
    for agent_id in sorted(wanted - current):
        goals.add_agent(session, goal_id, agent_id, now=now)


def add_routes(router: APIRouter, context: AppContext) -> None:
    def form_page(
        request: Request,
        session: Session,
        values: dict[str, Any],
        goal: Goal | None = None,
        rejected: Rejected | None = None,
    ) -> Response:
        members = goals.members(session, goal.id) if goal else []
        choices = [agent for agent in agents.list_all(session) if not agent.revoked_at or agent in members]
        return render_page(
            request,
            session,
            "goal_form.html",
            now=context.now(),
            status_code=rejected.status_code if rejected else 200,
            goal=goal,
            choices=choices,
            values=rejected.values if rejected else values,
            rejected=rejected,
        )

    @router.get("/goals/new")
    def new_goal(request: Request, agent: UUID | None = None) -> Response:
        with context.database.transaction() as session:
            active = [each.id for each in agents.list_all(session) if not each.revoked_at]
            chosen = [agent] if agent else active if len(active) == 1 else []
            return form_page(
                request, session, {"decision_policy": preferences.get(session).decision_policy, "agent_ids": chosen}
            )

    @router.post("/goals")
    def create_goal(
        request: Request,
        title: FormText = "",
        definition_of_done: FormText = "",
        constraints: FormText = "",
        due: FormText = "",
        due_offset: FormText = "",
        decision_policy: Annotated[DecisionPolicy, Form()] = DecisionPolicy.OWNER,
        agent_ids: Annotated[list[UUID] | None, Form()] = None,
    ) -> Response:
        typed = {
            "title": title,
            "definition_of_done": definition_of_done,
            "constraints": constraints,
            "decision_policy": decision_policy,
            "agent_ids": agent_ids or [],
        }
        try:
            with context.database.transaction() as session:
                now = context.now()
                goal = goals.create(session, **typed, deadline=deadline.parse(due, due_offset), now=now)
                members = connections.by_agent(session, goals.members(session, goal.id), now=now)
                unstarted = [agent_id for agent_id, connection in members.items() if not connection.has_started]
        except NightshiftError as error:
            problem = rejected("goal", error, **typed, due=due, due_offset=due_offset)
            with context.database.transaction() as session:
                return form_page(request, session, {}, rejected=problem)
        if len(unstarted) == len(members) == 1:
            return redirect(request, f"/agents/{unstarted[0]}", "Goal created. One step left.")
        return redirect(request, f"/goals/{goal.id}", "Goal created. Your agents will see it next time they check in.")

    @router.get("/goals/{goal_id:uuid}/live")
    def refresh_goal(request: Request, goal_id: UUID) -> Response:
        with context.database.transaction() as session:
            return goal_page(context, request, session, goal_id, live=True)

    @router.get("/goals/{goal_id:uuid}/tasks")
    def show_tasks(request: Request, goal_id: UUID) -> Response:
        with context.database.transaction() as session:
            return goal_page(context, request, session, goal_id)

    @router.get("/goals/{goal_id:uuid}/context")
    def show_goal_context(request: Request, goal_id: UUID) -> Response:
        with context.database.transaction() as session:
            written = notes.list_for_goal(session, goal_id)
            return render_page(
                request,
                session,
                "goal_context.html",
                now=context.now(),
                tab="context",
                goal=goals.get(session, goal_id),
                pending=approvals.list_pending(session, goal_id),
                own=[note for note in written if note.goal_id],
                shared=[note for note in written if not note.goal_id],
                names={agent.id: agent.name for agent in agents.list_all(session)},
            )

    @router.get("/goals/{goal_id:uuid}/edit")
    def edit_goal(request: Request, goal_id: UUID) -> Response:
        with context.database.transaction() as session:
            goal = goals.get(session, goal_id)
            values = {
                "title": goal.title,
                "definition_of_done": goal.definition_of_done,
                "constraints": goal.constraints,
                "decision_policy": goal.decision_policy,
                "due": deadline.field_value(goal.deadline),
                "due_offset": "",
                "agent_ids": [agent.id for agent in goals.members(session, goal_id)],
            }
            return form_page(request, session, values, goal)

    @router.post("/goals/{goal_id:uuid}/edit")
    def save_goal(
        request: Request,
        goal_id: UUID,
        title: FormText = "",
        definition_of_done: FormText = "",
        constraints: FormText = "",
        due: FormText = "",
        due_offset: FormText = "",
        decision_policy: Annotated[DecisionPolicy, Form()] = DecisionPolicy.OWNER,
        agent_ids: Annotated[list[UUID] | None, Form()] = None,
    ) -> Response:
        typed = {
            "title": title,
            "definition_of_done": definition_of_done,
            "constraints": constraints,
            "decision_policy": decision_policy,
        }
        try:
            with context.database.transaction() as session:
                now = context.now()
                goals.update(session, goal_id, **typed, deadline=deadline.parse(due, due_offset), now=now)
                _set_members(session, goal_id, set(agent_ids or []), now=now)
        except NightshiftError as error:
            problem = rejected("goal", error, **typed, due=due, due_offset=due_offset, agent_ids=agent_ids or [])
            with context.database.transaction() as session:
                return form_page(request, session, {}, goals.get(session, goal_id), problem)
        return redirect(request, f"/goals/{goal_id}/tasks", "Changes saved.")

    @router.post("/goals/{goal_id:uuid}/status")
    def set_goal_status(request: Request, goal_id: UUID, status: Annotated[GoalStatus, Form()]) -> Response:
        with context.database.transaction() as session:
            goals.set_status(session, goal_id, status, now=context.now())
        return redirect(request, f"/goals/{goal_id}", STATUS_NOTICES[status])

    @router.post("/goals/{goal_id:uuid}/members")
    def add_member(request: Request, goal_id: UUID, agent_id: Annotated[UUID, Form()]) -> Response:
        try:
            with context.database.transaction() as session:
                goals.add_agent(session, goal_id, agent_id, now=context.now())
        except NightshiftError as error:
            with context.database.transaction() as session:
                return goal_page(context, request, session, goal_id, rejected=rejected("members", error))
        return redirect(request, f"/goals/{goal_id}/tasks", "Agent added.")

    @router.post("/goals/{goal_id:uuid}/members/{agent_id:uuid}/remove")
    def remove_member(request: Request, goal_id: UUID, agent_id: UUID) -> Response:
        try:
            with context.database.transaction() as session:
                goals.remove_agent(session, goal_id, agent_id, now=context.now())
        except NightshiftError as error:
            with context.database.transaction() as session:
                return goal_page(context, request, session, goal_id, rejected=rejected("members", error))
        return redirect(request, f"/goals/{goal_id}/tasks", "Agent removed. Any task it held is open again.")

    @router.post("/goals/{goal_id:uuid}/tasks")
    def add_task(request: Request, goal_id: UUID, title: FormText = "", details: FormText = "") -> Response:
        try:
            with context.database.transaction() as session:
                tasks.add(session, goal_id, title, details, now=context.now())
        except NightshiftError as error:
            problem = rejected("task", error, title=title, details=details)
            with context.database.transaction() as session:
                return goal_page(context, request, session, goal_id, rejected=problem)
        return redirect(request, f"/goals/{goal_id}/tasks", "Task added.")

    @router.post("/goals/{goal_id:uuid}/tasks/{task_id:uuid}/cancel")
    def cancel_task(request: Request, goal_id: UUID, task_id: UUID) -> Response:
        try:
            with context.database.transaction() as session:
                tasks.cancel(session, task_id, now=context.now())
        except NightshiftError as error:
            with context.database.transaction() as session:
                return goal_page(context, request, session, goal_id, rejected=rejected("tasks", error))
        return redirect(request, f"/goals/{goal_id}/tasks", "Task cancelled.")
