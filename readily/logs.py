"""Logging, set up once.

Every module asks for its own logger, `logging.getLogger(__name__)`, and says what happened. This
module alone decides where that goes and how it looks: to standard error, one line each, so a
command's own output stays clean and a host collects the log without being told where to look.

READILY_LOG sets how much is said: DEBUG adds every model call with its time, WARNING leaves only trouble.
"""

from __future__ import annotations

import logging
import os
import sys

FORMAT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"
CHATTY = ("httpx", "httpcore", "anthropic")  # they log every request they make; only their trouble is wanted


def setup(level: str | None = None) -> None:
    """Call once, when the program starts. A level nobody has heard of means the usual one."""
    wanted = (level or os.environ.get("READILY_LOG") or "INFO").upper()
    known = wanted in logging.getLevelNamesMapping()
    logging.basicConfig(level=wanted if known else "INFO", format=FORMAT, datefmt="%Y-%m-%d %H:%M:%S", stream=sys.stderr)
    for name in CHATTY:
        logging.getLogger(name).setLevel(logging.WARNING)
    if not known:
        logging.getLogger(__name__).warning("READILY_LOG=%s is not a level; using INFO", wanted)
