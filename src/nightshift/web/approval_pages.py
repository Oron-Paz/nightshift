from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Form, Request, Response
from sqlalchemy.orm import Session

from nightshift.context import AppContext
from nightshift.errors import NightshiftError
from nightshift.models import Approval
from nightshift.services import agents, approvals, goals
from nightshift.web.forms import FormText, Rejected, redirect, rejected
from nightshift.web.goal_pages import goal_page
from nightshift.web.room_pages import room_page
from nightshift.web.templating import render_page

Back = Annotated[Literal["goal", "inbox", "room"], Form()]


def add_routes(router: APIRouter, context: AppContext) -> None:
    def inbox_page(
        request: Request, session: Session, *, template: str = "inbox.html", rejected: Rejected | None = None
    ) -> Response:
        pending = approvals.list_pending(session)
        goal_ids = {approval.goal_id for approval in pending}
        decisions = [decision for goal_id in goal_ids for decision in approvals.list_decisions(session, goal_id)]
        return render_page(
            request,
            session,
            template,
            now=context.now(),
            status_code=rejected.status_code if rejected else 200,
            pending=pending,
            goals_by_id={goal_id: goals.get(session, goal_id) for goal_id in goal_ids},
            decisions_by_id={decision.id: decision for decision in decisions},
            names={agent.id: agent.name for agent in agents.list_all(session)},
            rejected=rejected,
            back="inbox",
        )

    def refuse(request: Request, approval_id: UUID, back: str, problem: Rejected) -> Response:
        with context.database.transaction() as session:
            approval = session.get(Approval, approval_id)
            if approval and back != "inbox":
                show = room_page if back == "room" else goal_page
                return show(context, request, session, approval.goal_id, rejected=problem)
            return inbox_page(request, session, rejected=problem)

    def finished(request: Request, approval: Approval, back: str, notice: str) -> Response:
        goal = f"/goals/{approval.goal_id}"
        return redirect(request, {"inbox": "/inbox", "goal": goal, "room": f"{goal}/room#chat"}[back], notice)

    @router.get("/inbox")
    def show_inbox(request: Request) -> Response:
        with context.database.transaction() as session:
            return inbox_page(request, session)

    @router.get("/inbox/live")
    def refresh_inbox(request: Request) -> Response:
        with context.database.transaction() as session:
            return inbox_page(request, session, template="inbox_live.html")

    @router.post("/approvals/{approval_id:uuid}/decision")
    def resolve_decision(
        request: Request,
        approval_id: UUID,
        verdict: Annotated[Literal["approve", "reject"], Form()],
        note: FormText = "",
        back: Back = "inbox",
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
        request: Request, approval_id: UUID, choice: FormText = "", typed: FormText = "", back: Back = "inbox"
    ) -> Response:
        try:
            with context.database.transaction() as session:
                approval = approvals.answer_question(session, approval_id, choice or typed, now=context.now())
        except NightshiftError as error:
            return refuse(request, approval_id, back, rejected(str(approval_id), error, typed=typed))
        return finished(request, approval, back, "Answer sent. The agent will see it next time it checks in.")
