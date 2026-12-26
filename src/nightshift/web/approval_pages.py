from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Form, Request, Response

from nightshift.context import AppContext
from nightshift.errors import NightshiftError
from nightshift.models import Approval
from nightshift.services import approvals
from nightshift.web.forms import FormText, Rejected, redirect, rejected
from nightshift.web.goal_pages import goal_page
from nightshift.web.home_pages import home_page

Back = Annotated[Literal["goal", "home"], Form()]


def add_routes(router: APIRouter, context: AppContext) -> None:
    def refuse(request: Request, approval_id: UUID, back: str, problem: Rejected) -> Response:
        with context.database.transaction() as session:
            approval = session.get(Approval, approval_id)
            if approval and back == "goal":
                return goal_page(context, request, session, approval.goal_id, rejected=problem)
            return home_page(context, request, session, rejected=problem)

    def finished(request: Request, approval: Approval, back: str, notice: str) -> Response:
        return redirect(request, f"/goals/{approval.goal_id}" if back == "goal" else "/", notice)

    @router.post("/approvals/{approval_id:uuid}/decision")
    def resolve_decision(
        request: Request,
        approval_id: UUID,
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
        except NightshiftError as error:
            return refuse(request, approval_id, back, rejected(str(approval_id), error, note=note))
        return finished(request, approval, back, "Decision approved." if approve else "Decision rejected.")

    @router.post("/approvals/{approval_id:uuid}/answer")
    def answer_question(
        request: Request, approval_id: UUID, choice: FormText = "", typed: FormText = "", back: Back = "home"
    ) -> Response:
        try:
            with context.database.transaction() as session:
                approval = approvals.answer_question(session, approval_id, choice or typed, now=context.now())
        except NightshiftError as error:
            return refuse(request, approval_id, back, rejected(str(approval_id), error, typed=typed))
        return finished(request, approval, back, "Answer sent. The agent will see it next time it checks in.")
