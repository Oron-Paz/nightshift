import re
from dataclasses import dataclass

from fastapi import APIRouter, Request, Response

from nightshift import limits
from nightshift.context import AppContext
from nightshift.services import agents, goals, search
from nightshift.web import timeline
from nightshift.web.templating import render_page
from nightshift.web.timeline import Entry

BEFORE_MATCH = 60
EXCERPT = 240


@dataclass(frozen=True)
class Found:
    entry: Entry
    excerpt: list[tuple[str, bool]]


def add_routes(router: APIRouter, context: AppContext) -> None:
    @router.get("/search")
    def show_search(request: Request, q: str = "") -> Response:
        wanted = q[: limits.SEARCH].replace("\x00", "").strip()
        with context.database.transaction() as session:
            names = {agent.id: agent.name for agent in agents.list_all(session)}
            entries = timeline.entries(search.messages(session, wanted), names)
            return render_page(
                request,
                session,
                "search.html",
                now=context.now(),
                wanted=wanted,
                found=[Found(entry, _excerpt(entry, wanted.split())) for entry in entries],
                goal_titles={goal.id: goal.title for goal in goals.list_all(session)},
            )


def _excerpt(entry: Entry, words: list[str]) -> list[tuple[str, bool]]:
    """The part of a message around the first match, split into pieces that say whether they match."""
    pattern = re.compile("|".join(re.escape(word) for word in sorted(words, key=len, reverse=True)), re.IGNORECASE)
    text = " ".join(entry.body.split())
    first = pattern.search(text)
    start = max(0, first.start() - BEFORE_MATCH) if first else 0
    shown = text[start : start + EXCERPT]
    if start:
        shown = f"…{shown}"
    if start + EXCERPT < len(text):
        shown = f"{shown}…"
    pieces = re.split(f"({pattern.pattern})", shown, flags=re.IGNORECASE)
    return [(piece, number % 2 == 1) for number, piece in enumerate(pieces) if piece]
