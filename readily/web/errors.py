"""What she sees when something goes wrong, and what is written down about it.

Two cases. A page that is not there says so, as a page of the app. Anything nobody expected is
logged once, in full, under a short reference; she is shown the reference and none of the insides.
"""

from __future__ import annotations

import logging
import secrets

from fastapi import FastAPI, Request
from fastapi.templating import Jinja2Templates
from starlette.exceptions import HTTPException

log = logging.getLogger(__name__)


def add_error_pages(app: FastAPI, pages: Jinja2Templates) -> None:
    def page(request: Request, status: int, heading: str, message: str, reference: str = ""):
        context = {"status": status, "heading": heading, "message": message, "reference": reference}
        return pages.TemplateResponse(request, "error.html", context, status_code=status)

    @app.exception_handler(HTTPException)
    async def expected(request: Request, error: HTTPException):
        """A route said no on purpose: no such policy, no such page."""
        said = str(error.detail)
        return page(request, error.status_code, "Not found" if error.status_code == 404 else "That did not work", f"{said[:1].upper()}{said[1:]}.")

    @app.middleware("http")
    async def unexpected(request: Request, call_next):
        """The last stop for a fault in the tool. It is logged here and nowhere else, so it is in the log once."""
        try:
            return await call_next(request)
        except Exception as error:
            reference = secrets.token_hex(4)
            log.error("%s %s failed, reference %s", request.method, request.url.path, reference, exc_info=error)
            return page(request, 500, "Something went wrong", "The fault was written to the log. Go back and try again.", reference)
