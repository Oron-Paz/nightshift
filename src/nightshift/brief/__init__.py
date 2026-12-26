from datetime import datetime
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from nightshift.brief.lines import FINDING_CHARS, SNIPPET_CHARS
from nightshift.brief.note_view import build_note, list_notes
from nightshift.brief.render import TARGET_TOKENS, render
from nightshift.brief.state import load
from nightshift.brief.task_view import build_task
from nightshift.models import Agent, Event
from nightshift.quoting import UNTRUSTED_NOTICE, one_line
from nightshift.services import access, goals

__all__ = [
    "FINDING_CHARS",
    "SNIPPET_CHARS",
    "TARGET_TOKENS",
    "UNTRUSTED_NOTICE",
    "build",
    "build_note",
    "build_task",
    "list_notes",
    "start",
]


def start(session: Session, agent: Agent, *, now: datetime) -> str:
    """The brief itself when the agent has one active goal, which saves it a call. Otherwise a list."""
    you = f"You are {one_line(agent.name)}."
    active = goals.list_for_agent(session, agent)
    if not active:
        return f"{you} You have no active goals. Call wait_for_news to hear when you're added to one."
    if len(active) == 1:
        return build(session, agent, active[0].id, now=now)
    lines = [f"- {one_line(goal.title)} (goal_id: {goal.id})" for goal in active]
    return "\n".join([f"{you} Your active goals:", *lines, "", "Next: call get_brief with one of these goal_ids."])


def build(session: Session, agent: Agent, goal_id: UUID, *, now: datetime) -> str:
    access.membership(session, agent, goal_id)
    goal = access.lock_goal(session, goal_id)
    member = access.membership(session, agent, goal_id)
    newest = session.scalar(select(func.max(Event.id)).where(Event.goal_id == goal_id)) or 0
    member.last_event_offered = max(member.last_event_offered, newest)
    return render(load(session, agent, goal, member.last_event_seen, now=now))
