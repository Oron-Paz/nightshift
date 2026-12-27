from dataclasses import replace
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Form, Request, Response

from nightshift import waking
from nightshift.context import AppContext
from nightshift.errors import NightshiftError
from nightshift.models import Approval
from nightshift.services import approvals, wakeups
from nightshift.web.chat_pages import chat_page
from nightshift.web.forms import FormText, Rejected, redirect, rejected
from nightshift.web.goal_pages import goal_page
from nightshift.web.home_pages import home_page

Back = Annotated[Literal["goal", "home", "chat"], Form()]


def add_routes(router: APIRouter, context: AppContext) -> None:
    def refuse(request: Request, approval_id: UUID, back: str, problem: Rejected) -> Response:
        with context.database.transaction() as session:
            approval = session.get(Approval, approval_id)
            if approval and back == "chat":
                problem = replace(problem, form="message")
                return chat_page(context, request, session, approval.goal_id, rejected=problem)
            if approval and back == "goal":
                return goal_page(context, request, session, approval.goal_id, rejected=problem)
            return home_page(context, request, session, rejected=problem)

    def finished(request: Request, approval: Approval, back: str, notice: str) -> Response:
        if back == "chat":
            return redirect(request, f"/goals/{approval.goal_id}/chat")
        return redirect(request, f"/goals/{approval.goal_id}/tasks" if back == "goal" else "/", notice)

    @router.post("/approvals/{approval_id:uuid}/decision")
    def resolve_decision(
        request: Request,
        approval_id: UUID,
        background: BackgroundTasks,
        verdict: Annotated[Literal["approve", "reject"], Form()],
        note: FormText = "",
        back: Back = "home",
    ) -> Response:
        approve = verdict == "approve"
        try:
            with context.database.transaction() as session:
                approval = approvals.resolve_decision(
                    session, approval_id, approve=approve, note=note, now=context.now()
                )
                rings = wakeups.start_for_goal(session, approval.goal_id, now=context.now())
        except NightshiftError as error:
            return refuse(request, approval_id, back, rejected(str(approval_id), error, note=note))
        waking.ring_later(context, background, rings)
        verdict_notice = "Decision approved." if approve else "Decision rejected."
        return finished(request, approval, back, verdict_notice + waking.announce(rings))

    @router.post("/approvals/{approval_id:uuid}/pick")
    def pick_choice(
        request: Request,
        approval_id: UUID,
        background: BackgroundTasks,
        pick: Annotated[int, Form()],
        back: Back = "home",
    ) -> Response:
        try:
            with context.database.transaction() as session:
                approval = approvals.resolve_decision(session, approval_id, approve=True, pick=pick, now=context.now())
                rings = wakeups.start_for_goal(session, approval.goal_id, now=context.now())
        except NightshiftError as error:
            return refuse(request, approval_id, back, rejected(str(approval_id), error))
        waking.ring_later(context, background, rings)
        return finished(request, approval, back, "Choice sent." + waking.announce(rings))

    @router.post("/approvals/{approval_id:uuid}/answer")
    def answer_question(
        request: Request,
        approval_id: UUID,
        background: BackgroundTasks,
        choice: FormText = "",
        typed: FormText = "",
        back: Back = "home",
    ) -> Response:
        try:
            with context.database.transaction() as session:
                approval = approvals.answer_question(session, approval_id, choice or typed, now=context.now())
                rings = wakeups.start_for_goal(session, approval.goal_id, now=context.now())
        except NightshiftError as error:
            return refuse(request, approval_id, back, rejected(str(approval_id), error, typed=typed))
        waking.ring_later(context, background, rings)
        read_later = " The agent will see it next time it checks in."
        return finished(request, approval, back, "Answer sent." + waking.announce(rings, otherwise=read_later))
