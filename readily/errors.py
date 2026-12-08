"""Errors the tool expects, and the one way a failure is written down where it becomes a result.

Two kinds of failure. One the tool expects and can explain: a model that is rate limited, an upload
that is not a form, a key that is missing. Those are `ReadilyError`s, and their message is written
for the person using the tool. Everything else is a fault in the tool, and is logged in full.

A failure is caught in few places: where one failed row, passage, upload or run must not stop the
rest. Each of those places calls `report`, so what is logged and what is shown are decided once.
"""

from __future__ import annotations

import logging


class ReadilyError(Exception):
    """A failure the tool expects. The message says what happened and what to do, in plain words."""


def said(error: BaseException) -> str:
    """What an error says, or its kind when it says nothing."""
    return str(error) or type(error).__name__


def report(log: logging.Logger, doing: str, error: BaseException) -> str:
    """Log a failure at the place it is turned into a result, and return the words to show for it.

    An expected failure is one line. An unexpected one is logged with where it came from, because
    nobody has seen it before.
    """
    if isinstance(error, ReadilyError):
        log.warning("%s: %s", doing, error)
    else:
        log.error("%s: %s", doing, said(error), exc_info=error)
    return said(error)
