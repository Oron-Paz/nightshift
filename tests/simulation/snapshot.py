from collections.abc import Iterable
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from nightshift.models import Agent, Approval, Decision, Event, Goal, GoalAgent, Task

State = dict[str, dict[str, Any]]


def from_tables(session: Session, goal_id: UUID) -> State:
    goal = session.get_one(Goal, goal_id)
    members = session.scalars(
        select(Agent.name).join(GoalAgent, GoalAgent.agent_id == Agent.id).where(GoalAgent.goal_id == goal_id)
    )
    return {
        "goal": {
            "title": goal.title,
            "definition_of_done": goal.definition_of_done,
            "constraints": goal.constraints,
            "deadline": goal.deadline,
            "decision_policy": goal.decision_policy,
            "status": goal.status,
        },
        "members": dict.fromkeys(members, True),
        "tasks": {
            str(task.id): {
                "title": task.title,
                "details": task.details,
                "created_by": task.created_by,
                "status": task.status,
                "claimed_by": task.claimed_by,
                "lease_expires_at": task.lease_expires_at,
                "result": task.result,
            }
            for task in session.scalars(select(Task).where(Task.goal_id == goal_id))
        },
        "decisions": {
            str(decision.id): {
                "summary": decision.summary,
                "rationale": decision.rationale,
                "proposed_by": decision.proposed_by,
                "status": decision.status,
                "resolved_at": decision.resolved_at,
            }
            for decision in session.scalars(select(Decision).where(Decision.goal_id == goal_id))
        },
        "requests": {
            str(request.decision_id or request.id): {
                "question": request.question,
                "options": request.options,
                "requested_by": request.requested_by,
                "status": request.status,
                "answer": request.answer,
                "resolved_at": request.resolved_at,
            }
            for request in session.scalars(select(Approval).where(Approval.goal_id == goal_id))
        },
    }


def from_events(history: Iterable[Event]) -> State:
    state: State = {"goal": {}, "members": {}, "tasks": {}, "decisions": {}, "requests": {}}
    for event in history:
        _apply(state, event)
    return state


def _apply(state: State, event: Event) -> None:
    data = event.payload
    tasks, decisions, requests = state["tasks"], state["decisions"], state["requests"]
    match event.type:
        case "goal_created":
            state["goal"] = {**_goal_fields(data), "status": "active"}
        case "goal_updated":
            state["goal"] |= _goal_fields(data)
        case "goal_status_changed":
            assert state["goal"]["status"] == data["from"]
            state["goal"]["status"] = data["to"]
        case "agent_added":
            state["members"][data["agent"]] = True
        case "agent_removed":
            del state["members"][data["agent"]]
        case "task_added":
            tasks[data["task_id"]] = {
                "title": data["title"],
                "details": data["details"],
                "created_by": event.actor_id,
                "status": "open",
                "claimed_by": None,
                "lease_expires_at": None,
                "result": None,
            }
        case "lease_expired":
            task = tasks[data["task_id"]]
            assert task["status"] == "claimed" and task["lease_expires_at"] <= event.created_at
            task |= {"status": "open", "claimed_by": None, "lease_expires_at": None}
        case "task_claimed" | "task_claim_renewed":
            task = tasks[data["task_id"]]
            holder = None if event.type == "task_claimed" else event.actor_id
            assert task["claimed_by"] == holder
            expires_at = datetime.fromisoformat(data["lease_expires_at"])
            task |= {"status": "claimed", "claimed_by": event.actor_id, "lease_expires_at": expires_at}
        case "task_done":
            task = tasks[data["task_id"]]
            assert task["status"] == "claimed" and task["claimed_by"] == event.actor_id
            task |= {"status": "done", "lease_expires_at": None, "result": data["result"]}
        case "task_released" | "task_cancelled":
            status = "open" if event.type == "task_released" else "cancelled"
            tasks[data["task_id"]] |= {"status": status, "claimed_by": None, "lease_expires_at": None}
        case "decision_proposed":
            decisions[data["decision_id"]] = {
                "summary": data["summary"],
                "rationale": data["rationale"],
                "proposed_by": event.actor_id,
                "status": "proposed",
                "resolved_at": None,
            }
            requests[data["decision_id"]] = _request(event, data["summary"])
        case "decision_approved" | "decision_rejected":
            resolution = {"status": event.type.removeprefix("decision_"), "resolved_at": event.created_at}
            decisions[data["decision_id"]] |= resolution
            requests[data["decision_id"]] |= {**resolution, "answer": data["note"] or None}
        case "question_asked":
            requests[data["approval_id"]] = _request(event, data["question"], data["options"])
        case "question_answered":
            requests[data["approval_id"]] |= {
                "status": "answered",
                "answer": data["answer"],
                "resolved_at": event.created_at,
            }
        case "update_posted":
            pass
        case _:
            raise AssertionError(f"The timeline has an event nobody can explain: {event.type}")


def _goal_fields(data: dict[str, Any]) -> dict[str, Any]:
    if data.get("deadline"):
        return {**data, "deadline": datetime.fromisoformat(data["deadline"])}
    return data


def _request(event: Event, question: str, options: list[str] | None = None) -> dict[str, Any]:
    return {
        "question": question,
        "options": options,
        "requested_by": event.actor_id,
        "status": "pending",
        "answer": None,
        "resolved_at": None,
    }
