from pathlib import Path
from typing import Any

from fastapi import Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from nightshift.web import auth

HERE = Path(__file__).parent
templates = Jinja2Templates(directory=HERE / "templates")


def render(request: Request, template: str, *, status_code: int = 200, **values: Any) -> HTMLResponse:
    values |= {"csrf_token": auth.csrf_token(request), "is_owner": auth.is_owner(request)}
    return templates.TemplateResponse(request, template, values, status_code=status_code)
