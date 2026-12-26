import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import timedelta
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from nightshift import brief
from nightshift.models import Agent, Approval, Goal, GoalAgent, Task
from nightshift.services import approvals, goals, tasks, updates


class Office:
    def __init__(self, database, clock, make_agent, make_goal) -> None:
        self.database = database
        self.clock = clock
        self._make_goal = make_goal
        self.muse: Agent = make_agent("Muse")[0]
        self.grok: Agent = make_agent("Grok")[0]
        self.goal_id: UUID
        self._batch: Session | None = None

    @contextmanager
    def batch(self) -> Iterator[None]:
        with self.database.transaction() as self._batch:
            yield
        self._batch = None

    def open_goal(self, **values: Any) -> None:
        goal = self._make_goal(self.muse, self.grok)
        self.goal_id = goal.id
        with self.database.transaction() as session:
            for field, value in values.items():
                setattr(session.get_one(Goal, goal.id), field, value)

    def do(self, action: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        self.clock.advance(minutes=1)
        if self._batch:
            return action(self._batch, *args, now=self.clock(), **kwargs)
        with self.database.transaction() as session:
            return action(session, *args, now=self.clock(), **kwargs)

    def read(self, agent: Agent) -> str:
        with self.database.transaction() as session:
            return brief.build(session, agent, self.goal_id, now=self.clock())

    def add(self, title: str, details: str = "", *, by: Agent | None = None) -> Task:
        return self.do(tasks.add, self.goal_id, title, details, agent=by)

    def claim(self, agent: Agent, task: Task, **kwargs: Any) -> Task:
        return self.do(tasks.claim, agent, task.id, **kwargs)

    def finish(self, agent: Agent, task: Task, result: str = "Done.") -> None:
        self.do(tasks.finish, agent, task.id, "done", result)

    def release(self, agent: Agent, task: Task, result: str = "") -> None:
        self.do(tasks.finish, agent, task.id, "release", result)

    def complete(self, agent: Agent, title: str, result: str = "Done.") -> Task:
        task = self.add(title, by=agent)
        self.claim(agent, task)
        self.finish(agent, task, result)
        return task

    def post(self, agent: Agent, text: str, task: Task | None = None) -> None:
        self.do(updates.post, agent, self.goal_id, text, task.id if task else None)

    def propose(self, agent: Agent, summary: str, rationale: str = "Best value.") -> None:
        self.do(approvals.propose_decision, agent, self.goal_id, summary, rationale)

    def ask(self, agent: Agent, question: str, options: list[str] | None = None) -> None:
        self.do(approvals.ask_owner, agent, self.goal_id, question, options)

    def request(self, question: str) -> UUID:
        with self.database.transaction() as session:
            return session.scalars(select(Approval.id).where(Approval.question == question)).one()

    def answer(self, question: str, answer: str) -> None:
        self.do(approvals.answer_question, self.request(question), answer)

    def approve(self, summary: str, note: str = "") -> None:
        self.do(approvals.resolve_decision, self.request(summary), approve=True, note=note)

    def reject(self, summary: str, note: str = "") -> None:
        self.do(approvals.resolve_decision, self.request(summary), approve=False, note=note)

    def set_status(self, status: str) -> None:
        self.do(goals.set_status, self.goal_id, status)

    def cursor(self, agent: Agent) -> int:
        with self.database.transaction() as session:
            return session.get_one(GoalAgent, (self.goal_id, agent.id)).last_event_seen


@pytest.fixture
def office(database, clock, make_agent, make_goal) -> Office:
    office = Office(database, clock, make_agent, make_goal)
    office.open_goal(deadline=clock() + timedelta(days=30))
    return office


@pytest.fixture
def section() -> Callable[[str, str], str]:
    def find(text: str, title: str) -> str:
        match = re.search(rf"^## {re.escape(title)}\n(.*?)(?=\n\n## |\Z)", text, re.M | re.S)
        assert match, f"No section called {title}"
        return match[1]

    return find
