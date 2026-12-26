from collections.abc import Callable, Coroutine
from dataclasses import dataclass, field
from typing import Annotated, Any

from fastapi import Form, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import RedirectResponse
from fastapi.routing import APIRoute
from pydantic import AfterValidator

from nightshift.errors import Conflict, NightshiftError, NotFound
from nightshift.web.templating import NOTICE_KEY, render

NOT_FOUND = "That page doesn't exist, or what it showed has been removed."
MALFORMED = "Something in that form was missing or not allowed. Go back, check it and try again."


def _browser_newlines(value: str) -> str:
    return value.replace("\r\n", "\n")


FormText = Annotated[str, AfterValidator(_browser_newlines), Form()]


@dataclass(frozen=True)
class Rejected:
    """A form the server refused, with what the owner typed so the page can show it again."""

    form: str
    message: str
    status_code: int
    values: dict[str, Any] = field(default_factory=dict)


def rejected(form: str, error: NightshiftError, **values: Any) -> Rejected:
    status_code = 404 if isinstance(error, NotFound) else 409 if isinstance(error, Conflict) else 422
    return Rejected(form, str(error), status_code, values)


def redirect(request: Request, url: str, notice: str = "") -> RedirectResponse:
    if notice:
        request.session[NOTICE_KEY] = notice
    return RedirectResponse(url, status_code=303)


class PageRoute(APIRoute):
    """Shows errors as pages a person can read, where FastAPI would send JSON."""

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handle = super().get_route_handler()

        async def handle_with_error_page(request: Request) -> Response:
            try:
                return await handle(request)
            except NotFound:
                return render(request, "error.html", status_code=404, message=NOT_FOUND)
            except RequestValidationError:
                return render(request, "error.html", status_code=422, message=MALFORMED)
            except HTTPException as error:
                return render(request, "error.html", status_code=error.status_code, message=error.detail)

        return handle_with_error_page
