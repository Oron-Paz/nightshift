from collections import Counter
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from fastapi import Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from nightshift import limits, links
from nightshift.clock import format_time
from nightshift.models import GoalStatus
from nightshift.services import agents, approvals, goals, preferences, previews
from nightshift.web import auth, timeline
from nightshift.web.connecting import kind_named

HERE = Path(__file__).parent
NOTICE_KEY = "notice"
FOLDED_LINES, LINE_CHARS = 3, 80
MINUTE, HOUR, DAY = 60, 60 * 60, 24 * 60 * 60

templates = Jinja2Templates(directory=HERE / "templates")
templates.env.autoescape = True
templates.env.trim_blocks = True
templates.env.lstrip_blocks = True


def relative_time(value: datetime, now: datetime) -> str:
    seconds = (value - now).total_seconds()
    distance = abs(seconds)
    if distance < MINUTE:
        return "just now" if seconds <= 0 else "in under a minute"
    if distance < HOUR:
        amount = f"{int(distance // MINUTE)} min"
    elif distance < 2 * DAY:
        amount = f"{int(distance // HOUR)} h"
    else:
        amount = f"{int(distance // DAY)} days"
    return f"in {amount}" if seconds > 0 else f"{amount} ago"


def is_long(text: str, lines: int = FOLDED_LINES) -> bool:
    return sum(len(line) // LINE_CHARS + 1 for line in text.splitlines()) > lines


templates.env.filters["blocks"] = timeline.blocks
templates.env.filters["emphasis"] = timeline.emphasis
templates.env.filters["host"] = lambda link: (urlsplit(link).hostname or "").removeprefix("www.")
templates.env.tests["long"] = is_long
templates.env.filters["utc"] = format_time
templates.env.filters["utc_time"] = lambda value: value.astimezone(UTC).strftime("%H:%M UTC")
templates.env.filters["utc_day"] = lambda value: value.astimezone(UTC).strftime("%A %-d %B")
templates.env.filters["relative_to"] = relative_time
templates.env.filters["pieces"] = links.pieces
templates.env.globals["limits"] = limits


def render(request: Request, template: str, *, status_code: int = 200, **values: Any) -> HTMLResponse:
    values |= {
        "csrf_token": auth.csrf_token(request),
        "is_owner": auth.is_owner(request),
        "take_notice": lambda: request.session.pop(NOTICE_KEY, None),
    }
    return templates.TemplateResponse(request, template, values, status_code=status_code)


def render_page(
    request: Request, session: Session, template: str, *, now: datetime, status_code: int = 200, **values: Any
) -> HTMLResponse:
    waiting = Counter(approval.goal_id for approval in approvals.list_pending(session))
    unfinished = [goal for goal in goals.list_all(session) if goal.status in (GoalStatus.ACTIVE, GoalStatus.PAUSED)]
    values |= {
        "now": now,
        "waiting_count": waiting.total(),
        "sidebar_goals": [(goal, waiting[goal.id]) for goal in unfinished],
        "cards_for": partial(previews.cards, session, now=now),
        "theme": preferences.get(session).theme,
        "brands": {agent.name: kind_named(agent.kind).brand for agent in agents.list_all(session)},
    }
    return render(request, template, status_code=status_code, **values)
