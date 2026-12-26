from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Form, Request, Response
from sqlalchemy.orm import Session

from nightshift.context import AppContext
from nightshift.errors import NightshiftError
from nightshift.models import Agent, DecisionPolicy, DecisionStatus, Goal, GoalStatus, Task, TaskStatus
from nightshift.services import agents, approvals, events, goals, tasks
from nightshift.web import deadline, timeline
from nightshift.web.forms import FormText, Rejected, redirect, rejected
from nightshift.web.templating import render_page

TIMELINE_PAGE = 30
ACTIVITY_EVENTS = 500
STATUS_NOTICES = {
    GoalStatus.ACTIVE: "Goal resumed. Agents can work on it again.",
    GoalStatus.PAUSED: "Goal paused. Agents can't change it until you resume.",
    GoalStatus.DONE: "Goal marked done.",
    GoalStatus.CANCELLED: "Goal cancelled.",
}


@dataclass(frozen=True)
class GoalRow:
    goal: Goal
    waiting: int
    done: int
    total: int
    members: list[Agent]
    last_active: datetime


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
    template: str = "goal.html",
    before: int | None = None,
    rejected: Rejected | None = None,
) -> Response:
    now = context.now()
    goal = goals.get(session, goal_id)
    everyone = agents.list_all(session)
    members = goals.members(session, goal_id)
    member_ids = {agent.id for agent in members}
    names = {agent.id: agent.name for agent in everyone}
    page = events.timeline(session, goal_id, before=before, limit=TIMELINE_PAGE + 1)
    recent = events.timeline(session, goal_id, limit=ACTIVITY_EVENTS)
    decisions = approvals.list_decisions(session, goal_id)
    return render_page(
        request,
        session,
        template,
        now=now,
        status_code=rejected.status_code if rejected else 200,
        goal=goal,
        names=names,
        members=members,
        candidates=[agent for agent in everyone if agent.id not in member_ids and not agent.revoked_at],
        pending=approvals.list_pending(session, goal_id),
        decisions_by_id={decision.id: decision for decision in decisions},
        resolved=[decision for decision in decisions if decision.status != DecisionStatus.PROPOSED][::-1],
        tasks=_group(tasks.list_for_goal(session, goal_id), now),
        lanes=timeline.activity(recent, members, now=now),
        entries=timeline.entries(page[:TIMELINE_PAGE], names),
        older=page[TIMELINE_PAGE - 1].id if len(page) > TIMELINE_PAGE else None,
        before=before,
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


def _goal_row(session: Session, goal: Goal, waiting: int) -> GoalRow:
    counted = [task for task in tasks.list_for_goal(session, goal.id) if task.status != TaskStatus.CANCELLED]
    return GoalRow(
        goal=goal,
        waiting=waiting,
        done=sum(task.status == TaskStatus.DONE for task in counted),
        total=len(counted),
        members=goals.members(session, goal.id),
        last_active=events.timeline(session, goal.id, limit=1)[0].created_at,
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

    @router.get("/")
    def list_goals(request: Request) -> Response:
        with context.database.transaction() as session:
            pending = approvals.list_pending(session)
            waiting = Counter(approval.goal_id for approval in pending)
            rows = [_goal_row(session, goal, waiting[goal.id]) for goal in goals.list_all(session)]
            order = [GoalStatus.ACTIVE, GoalStatus.PAUSED, GoalStatus.DONE, GoalStatus.CANCELLED]
            rows.sort(key=lambda row: (row.waiting == 0, order.index(GoalStatus(row.goal.status))))
            ended = (GoalStatus.DONE, GoalStatus.CANCELLED)
            everyone = agents.list_all(session)
            working = [agent for agent in everyone if not agent.revoked_at]
            now = context.now()
            return render_page(
                request,
                session,
                "goals.html",
                now=now,
                lanes=timeline.activity(events.recent(session, limit=ACTIVITY_EVENTS), working, now=now),
                current=[row for row in rows if row.waiting or row.goal.status not in ended],
                ended=[row for row in rows if not row.waiting and row.goal.status in ended],
                has_agents=bool(working),
                pending=pending,
                names={agent.id: agent.name for agent in everyone},
                titles={row.goal.id: row.goal.title for row in rows},
                decisions_by_id={
                    decision.id: decision
                    for goal_id in waiting
                    for decision in approvals.list_decisions(session, goal_id)
                },
            )

    @router.get("/goals/new")
    def new_goal(request: Request) -> Response:
        with context.database.transaction() as session:
            return form_page(request, session, {"decision_policy": DecisionPolicy.OWNER, "agent_ids": []})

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
                goal = goals.create(session, **typed, deadline=deadline.parse(due, due_offset), now=context.now())
        except NightshiftError as error:
            problem = rejected("goal", error, **typed, due=due, due_offset=due_offset)
            with context.database.transaction() as session:
                return form_page(request, session, {}, rejected=problem)
        return redirect(request, f"/goals/{goal.id}", "Goal created. Your agents will see it next time they check in.")

    @router.get("/goals/{goal_id:uuid}")
    def show_goal(request: Request, goal_id: UUID, before: int | None = None) -> Response:
        with context.database.transaction() as session:
            return goal_page(context, request, session, goal_id, before=before)

    @router.get("/goals/{goal_id:uuid}/live")
    def refresh_goal(request: Request, goal_id: UUID, before: int | None = None) -> Response:
        with context.database.transaction() as session:
            return goal_page(context, request, session, goal_id, template="goal_live.html", before=before)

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
        return redirect(request, f"/goals/{goal_id}", "Changes saved.")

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
        return redirect(request, f"/goals/{goal_id}", "Agent added.")

    @router.post("/goals/{goal_id:uuid}/members/{agent_id:uuid}/remove")
    def remove_member(request: Request, goal_id: UUID, agent_id: UUID) -> Response:
        try:
            with context.database.transaction() as session:
                goals.remove_agent(session, goal_id, agent_id, now=context.now())
        except NightshiftError as error:
            with context.database.transaction() as session:
                return goal_page(context, request, session, goal_id, rejected=rejected("members", error))
        return redirect(request, f"/goals/{goal_id}", "Agent removed. Any task it held is open again.")

    @router.post("/goals/{goal_id:uuid}/tasks")
    def add_task(request: Request, goal_id: UUID, title: FormText = "", details: FormText = "") -> Response:
        try:
            with context.database.transaction() as session:
                tasks.add(session, goal_id, title, details, now=context.now())
        except NightshiftError as error:
            problem = rejected("task", error, title=title, details=details)
            with context.database.transaction() as session:
                return goal_page(context, request, session, goal_id, rejected=problem)
        return redirect(request, f"/goals/{goal_id}", "Task added.")

    @router.post("/goals/{goal_id:uuid}/tasks/{task_id:uuid}/cancel")
    def cancel_task(request: Request, goal_id: UUID, task_id: UUID) -> Response:
        try:
            with context.database.transaction() as session:
                tasks.cancel(session, task_id, now=context.now())
        except NightshiftError as error:
            with context.database.transaction() as session:
                return goal_page(context, request, session, goal_id, rejected=rejected("tasks", error))
        return redirect(request, f"/goals/{goal_id}", "Task cancelled.")
