"""Jev, TypeSafe's decision model, through TypeSafe's own API. The only file that names this vendor."""

from __future__ import annotations

import json
import logging
import os
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor

from readily.core.decide import DecisionError

log = logging.getLogger(__name__)


class JevModel:
    """A `DecisionModel`. It reads and rates; it writes nothing.

    One request carries one text and any number of yes-or-no questions. Credentials come from
    the environment (TYPESAFE_API_KEY). Which release to use comes from `readily.config`,
    through the constructor.
    """

    URL = "https://api.typesafe.ai/v1/systemone"

    def __init__(self, name: str, workers: int = 8, post: Callable[[dict], dict] | None = None):
        self.name = name
        self.tokens = 0  # input tokens read, as the API reports them; output is not charged
        self._workers = workers
        self._post = post or self._http
        self._lock = threading.Lock()
        if post is None and not os.environ.get("TYPESAFE_API_KEY"):
            raise DecisionError("no decision model key is set; add TYPESAFE_API_KEY to .env")

    def answers(self, text: str, questions: Sequence[str]) -> list[float]:
        asked = {f"q{n}": {"type": "noul", "instructions": question} for n, question in enumerate(questions)}
        reply = self._patiently({"model": self.name, "state": text, "questions": asked})
        with self._lock:
            self.tokens += int((reply.get("usage") or {}).get("input_tokens") or 0)
        try:
            return [float(reply["answers"][name]["noul"]) for name in asked]
        except (KeyError, TypeError, ValueError) as error:
            raise DecisionError(f"the reply had no answer for every question: {error!r}") from error

    def chances(self, question: str, texts: Sequence[str]) -> list[float]:
        with ThreadPoolExecutor(self._workers) as pool:
            return [rated[0] for rated in pool.map(lambda text: self.answers(text, [question]), texts)]

    def _patiently(self, body: dict) -> dict:
        """Wait and try again when the service is busy; anything else is an error at once."""
        for attempt in range(6):
            try:
                return self._post(body)
            except _Busy as busy:
                wait = min(30, 2**attempt)
                log.warning("the decision model is busy (%s); try %d of 6, waiting %ds", busy.__cause__ or "no reply", attempt + 1, wait)
                time.sleep(wait)
        raise DecisionError("the decision model stayed busy after six tries")

    def _http(self, body: dict) -> dict:
        request = urllib.request.Request(
            self.URL,
            data=json.dumps(body).encode(),
            headers={"Authorization": f"Bearer {os.environ['TYPESAFE_API_KEY']}", "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                return json.load(response)
        except urllib.error.HTTPError as error:
            if error.code == 429 or error.code >= 500:
                raise _Busy from error
            raise DecisionError(f"the decision model answered {error.code}: {error.read()[:200].decode(errors='replace')}") from error
        except (urllib.error.URLError, TimeoutError) as error:
            raise _Busy from error
        except ValueError as error:  # it answered, and not in JSON
            raise DecisionError("the decision model's reply could not be read") from error


class _Busy(Exception):
    """Rate limited, overloaded or unreachable: worth another try."""
