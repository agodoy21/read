"""The door: one password for the whole app, asked for by the browser itself.

Off unless READILY_PASSWORD is set. Worth setting on a server: the pages show the plan's policies
and can spend the model key. It is the browser's own sign-in box (HTTP Basic), so there is no
sign-in page, no session and nothing stored. One password, any name.
"""

from __future__ import annotations

import base64
import binascii
import logging
import secrets

from fastapi import FastAPI, Request
from fastapi.responses import PlainTextResponse

log = logging.getLogger(__name__)
HEALTH = "/healthz"  # what the host asks to learn the app is up. It is open, and says nothing about the data.


def knows(header: str, password: str) -> bool:
    """Whether an Authorization header carries the password."""
    scheme, _, encoded = header.partition(" ")
    if scheme.lower() != "basic":
        return False
    try:
        _, _, given = base64.b64decode(encoded, validate=True).decode().partition(":")
    except (binascii.Error, UnicodeDecodeError):
        return False
    return secrets.compare_digest(given.encode(), password.encode())  # compared in constant time


def add_gate(app: FastAPI, password: str) -> None:
    """Ask every request but the health check for the password."""

    @app.middleware("http")
    async def gate(request: Request, call_next):
        if request.url.path == HEALTH or knows(request.headers.get("authorization", ""), password):
            return await call_next(request)
        if "authorization" in request.headers:  # a first visit carries none; this one tried, and was wrong
            log.warning("a wrong password was given for %s", request.url.path)
        return PlainTextResponse("Sign in to continue.", 401, {"WWW-Authenticate": 'Basic realm="Readily", charset="UTF-8"'})
