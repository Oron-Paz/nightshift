import heapq
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from random import Random
from uuid import UUID

from fastapi import FastAPI

from nightshift.app import create_app
from nightshift.brief.text import estimate_tokens
from nightshift.config import Settings
from nightshift.db import Database
from nightshift.models import Event
from nightshift.services import agents, events, goals

from . import owner, snapshot
from .behaviour import wake_up
from .reading import is_brief
from .toolbox import Call, Crash, Faults, Toolbox, connect

START = datetime(2026, 1, 5, tzinfo=UTC)
CALL_TAKES = timedelta(minutes=2)
OWNER_HOURS = (8, 13, 20)
OWNER = "Owner"
CALLS_TO_READ_A_BRIEF = 1


@dataclass(frozen=True)
class Persona:
    name: str
    first_wake: timedelta
    every: timedelta
    down_after_crash: timedelta


@dataclass(frozen=True)
class Scenario:
    seed: int = 1
    days: int = 10
    faults: Faults = field(default_factory=lambda: Faults(0.08, 0.08, 0.2))
    wordiness: int = 0
    personas: tuple[Persona, ...] = (
        Persona("Muse", timedelta(hours=1), timedelta(hours=4), timedelta(hours=30)),
        Persona("Grok", timedelta(hours=3), timedelta(hours=7), timedelta(hours=12)),
        Persona("Duet", timedelta(hours=6), timedelta(hours=11), timedelta(hours=0)),
    )


@dataclass(frozen=True)
class Shift:
    agent: str
    start: datetime
    end: datetime
    crashed: bool


@dataclass(frozen=True)
class Outcome:
    calls: list[Call]
    shifts: list[Shift]
    history: list[Event]
    names: dict[UUID | None, str]
    checkpoints: int
    log: list[str]

    @property
    def finished_at(self) -> datetime | None:
        ends = [e.created_at for e in self.history if e.type == "goal_status_changed" and e.payload["to"] == "done"]
        return ends[-1] if ends else None

    @property
    def longest_brief(self) -> float:
        return max(estimate_tokens(call.reply) for call in self.calls if is_brief(call.reply))

    def events(self, type: str) -> list[Event]:
        return [event for event in self.history if event.type == type]


class SteppingClock:
    def __init__(self) -> None:
        self.current = START

    def __call__(self) -> datetime:
        return self.current

    def tick(self) -> datetime:
        self.current += CALL_TAKES
        return self.current


class World:
    def __init__(
        self, scenario: Scenario, settings: Settings, database: Database, echo: Callable[[str], None] | None = None
    ) -> None:
        self.scenario = scenario
        self.settings = settings
        self.database = database
        self.echo = echo
        self.rng = Random(scenario.seed)
        self.clock = SteppingClock()
        self.calls: list[Call] = []
        self.shifts: list[Shift] = []
        self.log: list[str] = []
        self.unwritten: list[tuple[datetime, str, str]] = []
        self.checkpoints = 0
        self.seen_events = 0

    async def run(self) -> Outcome:
        self._write("Day 1")
        self._create_goal()
        app = create_app(self.settings, clock=self.clock)
        async with app.router.lifespan_context(app):
            await self._live(app)
        with self.database.transaction() as session:
            history = events.timeline(session, self.goal_id, limit=100_000)[::-1]
        return Outcome(self.calls, self.shifts, history, self.names, self.checkpoints, self.log)

    def _create_goal(self) -> None:
        with self.database.transaction() as session:
            created = [agents.create(session, p.name, "simulated", now=START) for p in self.scenario.personas]
            self.tokens = {agent.name: token for agent, token in created}
            self.names: dict[UUID | None, str] = {None: OWNER, **{agent.id: agent.name for agent, _ in created}}
            self.goal_id = goals.create(
                session,
                title="Plan a 3-day Tahoe trip",
                definition_of_done=(
                    "One plan the owner has agreed to, covering lodging, transport, activities, food, budget."
                ),
                constraints="Under $400 in total. Research only: don't book anything.",
                deadline=START + timedelta(days=self.scenario.days),
                agent_ids=[agent.id for agent, _ in created],
                now=START,
            ).id
        self._checkpoint()

    async def _live(self, app: FastAPI) -> None:
        personas = {persona.name: persona for persona in self.scenario.personas}
        agenda = [(START + persona.first_wake, persona.name) for persona in self.scenario.personas]
        agenda += [
            (START + timedelta(days=day, hours=hour), OWNER)
            for day in range(self.scenario.days)
            for hour in OWNER_HOURS
        ]
        heapq.heapify(agenda)
        end = START + timedelta(days=self.scenario.days)
        while agenda and not self.done:
            at, who = heapq.heappop(agenda)
            if at >= end:
                break
            self._advance_to(at)
            if who == OWNER:
                self._owner_checks_in()
                continue
            persona = personas[who]
            shift = await self._agent_shift(app, persona)
            self.shifts.append(shift)
            delay = persona.every + timedelta(minutes=self.rng.randint(-20, 20))
            heapq.heappush(agenda, (at + delay + (persona.down_after_crash if shift.crashed else timedelta()), who))

    async def _agent_shift(self, app: FastAPI, persona: Persona) -> Shift:
        start = self.clock()
        crashed = False
        async with connect(app, self.settings.mcp_url, self.tokens[persona.name]) as client:
            tools = Toolbox(
                agent=persona.name,
                client=client,
                rng=self.rng,
                faults=self.scenario.faults,
                tick=self.clock.tick,
                calls=self.calls,
                log=lambda line: self._note(persona.name, f"({line})"),
            )
            calls_before = len(self.calls)
            try:
                await wake_up(tools, self.rng, wordiness=self.scenario.wordiness)
            except Crash:
                crashed = True
            if crashed:
                self._note(persona.name, "(crashed while holding a task)")
            elif len(self.calls) == calls_before + CALLS_TO_READ_A_BRIEF:
                self._note(persona.name, "(read the brief and found nothing to do)")
        self._checkpoint()
        return Shift(persona.name, start, self.clock(), crashed)

    def _owner_checks_in(self) -> None:
        with self.database.transaction() as session:
            actions = owner.check_inbox(session, self.clock.tick())
        if not actions:
            self._note(OWNER, "(checked an empty inbox)")
        self._checkpoint()

    def _checkpoint(self) -> None:
        with self.database.transaction() as session:
            history = events.timeline(session, self.goal_id, limit=100_000)[::-1]
            current = snapshot.from_tables(session, self.goal_id)
        explained = snapshot.from_events(history)
        assert explained == current, f"The timeline explains {explained}, but the tables say {current}"
        self.checkpoints += 1
        self.done = current["goal"]["status"] == "done"
        for event in history[self.seen_events :]:
            actor = "NightShift" if event.actor_type == "system" else self.names[event.actor_id]
            self.unwritten.append((event.created_at, actor, _describe(event)))
        self.seen_events = len(history)
        for at, who, line in sorted(self.unwritten, key=lambda entry: (entry[0], entry[2].startswith("("))):
            self._write(f"  {at.astimezone(UTC):%H:%M}  {who:<10}  {line}")
        self.unwritten.clear()

    def _advance_to(self, at: datetime) -> None:
        earliest = self.clock() + CALL_TAKES
        if max(at, earliest).date() != self.clock().date():
            self._write(f"\nDay {(max(at, earliest) - START).days + 1}")
        self.clock.current = max(at, earliest)

    def _note(self, who: str, text: str) -> None:
        self.unwritten.append((self.clock(), who, text))

    def _write(self, line: str) -> None:
        self.log.append(line)
        if self.echo:
            self.echo(line)


def _describe(event: Event) -> str:
    data = event.payload
    subject = next((data[key] for key in ("title", "summary", "question", "agent", "text") if key in data), "")
    detail = next((data[key] for key in ("result", "answer", "note", "holder", "to", "text") if data.get(key)), "")
    line = f"{event.type.replace('_', ' ')}: {subject}" if subject else event.type.replace("_", " ")
    return f"{line} -> {detail[:160]}" if detail and detail != subject else line
