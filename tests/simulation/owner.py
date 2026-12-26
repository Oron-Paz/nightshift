from datetime import datetime

from sqlalchemy.orm import Session

from nightshift.models import GoalStatus
from nightshift.services import approvals, goals

from .behaviour import COMPLETE_QUESTION

BUDGET = 160


def check_inbox(session: Session, now: datetime) -> list[str]:
    actions = []
    for request in approvals.list_pending(session):
        if request.decision_id:
            price = int(request.question.rpartition("$")[2])
            affordable = price <= BUDGET
            note = "" if affordable else f"Too expensive. Keep it under ${BUDGET}."
            approvals.resolve_decision(session, request.id, approve=affordable, note=note, now=now)
            actions.append(f"{'approved' if affordable else 'rejected'} «{request.question}»")
        elif request.question == COMPLETE_QUESTION:
            approvals.answer_question(session, request.id, "Yes, thank you.", now=now)
            goals.set_status(session, request.goal_id, GoalStatus.DONE, now=now)
            actions.append("confirmed the goal is complete")
        else:
            answer = request.options[0] if request.options else "You decide."
            approvals.answer_question(session, request.id, answer, now=now)
            actions.append(f"answered «{request.question}» with {answer}")
    return actions
