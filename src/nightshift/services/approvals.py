from datetime import datetime
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from nightshift import limits
from nightshift.errors import Conflict, Invalid, NotFound
from nightshift.models import (
    Agent,
    Approval,
    ApprovalStatus,
    Decision,
    DecisionPolicy,
    DecisionStatus,
    EventType,
)
from nightshift.services import access, events, preferences, previews, validation


def propose_decision(
    session: Session, agent: Agent, goal_id: UUID, summary: str, rationale: str, *, now: datetime
) -> Decision:
    goal = access.lock_for_agent_write(session, agent, goal_id)
    automatic = goal.decision_policy == DecisionPolicy.AUTO and _may_approve_automatically(session, goal_id)
    if not automatic:
        _check_pending_limit(session, agent, goal_id)
    decision = Decision(
        goal_id=goal_id,
        proposed_by=agent.id,
        summary=validation.text(summary, "Summary", limits.SUMMARY),
        rationale=validation.text(rationale, "Rationale", limits.RATIONALE),
        created_at=now,
    )
    session.add(decision)
    session.flush()
    payload = {"decision_id": str(decision.id), "summary": decision.summary, "rationale": decision.rationale}
    events.record(session, goal_id, EventType.DECISION_PROPOSED, payload, now=now, agent=agent)
    previews.ask(session, f"{decision.summary}\n{decision.rationale}", now=now)
    if automatic:
        decision.status = DecisionStatus.APPROVED
        decision.resolved_at = now
        approved = {"decision_id": str(decision.id), "summary": decision.summary, "policy": "auto"}
        events.record(session, goal_id, EventType.DECISION_APPROVED, approved, now=now, system=True)
    else:
        session.add(
            Approval(
                goal_id=goal_id,
                requested_by=agent.id,
                decision_id=decision.id,
                question=decision.summary,
                created_at=now,
            )
        )
    return decision


def ask_owner(
    session: Session, agent: Agent, goal_id: UUID, question: str, options: list[str] | None = None, *, now: datetime
) -> Approval:
    access.lock_for_agent_write(session, agent, goal_id)
    _check_pending_limit(session, agent, goal_id)
    if options and len(options) > limits.OPTIONS_COUNT:
        raise Invalid(f"Give at most {limits.OPTIONS_COUNT} options.")
    approval = Approval(
        goal_id=goal_id,
        requested_by=agent.id,
        question=validation.text(question, "Question", limits.QUESTION),
        options=[validation.text(option, "Option", limits.OPTION) for option in options] if options else None,
        created_at=now,
    )
    session.add(approval)
    session.flush()
    payload = {"approval_id": str(approval.id), "question": approval.question, "options": approval.options}
    events.record(session, goal_id, EventType.QUESTION_ASKED, payload, now=now, agent=agent)
    return approval


def resolve_decision(session: Session, approval_id: UUID, *, approve: bool, note: str = "", now: datetime) -> Approval:
    approval = _lock_pending(session, approval_id)
    if approval.decision_id is None:
        raise Invalid("That's a question. Answer it instead.")
    decision = session.get_one(Decision, approval.decision_id)
    note = validation.text(note, "Note", limits.ANSWER, required=False)
    decision.status = DecisionStatus.APPROVED if approve else DecisionStatus.REJECTED
    decision.resolved_at = now
    approval.status = ApprovalStatus.APPROVED if approve else ApprovalStatus.REJECTED
    approval.answer = note or None
    approval.resolved_at = now
    event = EventType.DECISION_APPROVED if approve else EventType.DECISION_REJECTED
    payload = {"decision_id": str(decision.id), "summary": decision.summary, "note": note}
    events.record(session, approval.goal_id, event, payload, now=now)
    return approval


def answer_question(session: Session, approval_id: UUID, answer: str, *, now: datetime) -> Approval:
    approval = _lock_pending(session, approval_id)
    if approval.decision_id is not None:
        raise Invalid("That's a decision. Approve or reject it instead.")
    approval.answer = validation.text(answer, "Answer", limits.ANSWER)
    approval.status = ApprovalStatus.ANSWERED
    approval.resolved_at = now
    payload = {"approval_id": str(approval.id), "question": approval.question, "answer": approval.answer}
    events.record(session, approval.goal_id, EventType.QUESTION_ANSWERED, payload, now=now)
    return approval


def list_pending(session: Session, goal_id: UUID | None = None) -> list[Approval]:
    query = select(Approval).where(Approval.status == ApprovalStatus.PENDING).order_by(Approval.created_at, Approval.id)
    if goal_id:
        query = query.where(Approval.goal_id == goal_id)
    return list(session.scalars(query))


def list_decisions(session: Session, goal_id: UUID) -> list[Decision]:
    return list(
        session.scalars(select(Decision).where(Decision.goal_id == goal_id).order_by(Decision.created_at, Decision.id))
    )


def _may_approve_automatically(session: Session, goal_id: UUID) -> bool:
    approved = session.scalar(
        select(func.count()).where(Decision.goal_id == goal_id, Decision.status == DecisionStatus.APPROVED)
    )
    return (approved or 0) < limits.AUTO_APPROVED_DECISIONS_PER_GOAL


def _check_pending_limit(session: Session, agent: Agent, goal_id: UUID) -> None:
    pending = session.scalar(
        select(func.count())
        .select_from(Approval)
        .where(
            Approval.goal_id == goal_id,
            Approval.requested_by == agent.id,
            Approval.status == ApprovalStatus.PENDING,
        )
    )
    if pending and pending >= preferences.get(session).requests_per_agent:
        raise Conflict(
            f"You already have {pending} requests waiting for the owner. Work on something else until they're resolved."
        )


def _lock_pending(session: Session, approval_id: UUID) -> Approval:
    approval = session.get(Approval, approval_id)
    if approval is None:
        raise NotFound("No such approval.")
    access.lock_goal(session, approval.goal_id)
    session.refresh(approval)
    if approval.status != ApprovalStatus.PENDING:
        raise Conflict(f"That was already {approval.status}.")
    return approval
