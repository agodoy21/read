"""A review's rows as the pages show them, and the runs that assess them in the background."""

from __future__ import annotations

import logging
import os
import threading
from collections.abc import Callable, Collection
from dataclasses import dataclass

from readily import wiring
from readily.core.answers import LABELS, Answer
from readily.core.library import Library
from readily.core.review import ComplianceReview, assess_all
from readily.core.sources import Extraction, QuestionnaireParser
from readily.domain import Requirement
from readily.errors import ReadilyError, report, said
from readily.infra.store import Store
from readily.web.activity import Activity, name_of

log = logging.getLogger(__name__)

PENDING = {"error": "Could not assess", "waiting": "Waiting", "not_run": "Not run yet"}
NO_KEY = "No model key is set. Add ANTHROPIC_API_KEY to .env, restart, then press Run."


@dataclass(frozen=True)
class Row(Answer):
    """An answer as the review page shows it: with whether it is waiting its turn, or failed."""

    error: str | None = None
    waiting: bool = False

    @property
    def key(self) -> str:
        if self.verdict:
            return self.verdict.value
        if self.error:
            return "error"
        return "waiting" if self.waiting else "not_run"

    @property
    def status(self) -> str:
        return LABELS[self.verdict] if self.verdict else PENDING[self.key]


def rows_to_check(store: Store, document_id: str) -> list[Requirement]:
    """A review's rows: a form's questions, or a Guide's obligations on the plan. `LookupError` when it has not been read."""
    extraction = store.extraction(document_id, Extraction)
    if extraction is None:
        raise LookupError("no such review")
    guide = store.guide(document_id) is not None
    return [r for r in extraction.requirements if not guide or r.actor == "plan"]


class Runs:
    """Reviews being assessed in the background, and the rows that failed."""

    def __init__(
        self,
        store: Store,
        review: Callable[[str], ComplianceReview],
        workers: int = 1,
        requirements: Callable[[str], list[Requirement]] | None = None,
        activity: Activity | None = None,
    ):
        self._store = store
        self._activity = activity or Activity()  # where a run says how far it has got, for every page to show
        self._review = review
        self._workers = workers  # questions assessed at once
        self._requirements = requirements or (lambda document_id: rows_to_check(store, document_id))
        self._queued: set[str] = set()  # rows waiting for their turn or being assessed
        self._running: set[str] = set()
        self._errors: dict[str, str] = {}
        self._blocked: dict[str, str] = {}

    def start(self, document_id: str, only: Collection[str] | None = None) -> None:
        """Assess every row that has no finding yet, or only the rows with these ids.

        Safe to call again: finished rows are kept.
        """
        if document_id in self._running:
            return
        try:
            review = self._review(document_id)
        except (RuntimeError, ReadilyError) as error:  # no key, or a model that cannot be set up: say so beside the Run button
            self._blocked[document_id] = said(error)
            self._task(document_id).stop(said(error))
            log.warning("review %s was not started: %s", document_id[:8], error)
            return
        self._blocked.pop(document_id, None)
        self._running.add(document_id)
        threading.Thread(target=self._work, args=(document_id, review, only), daemon=True).start()

    def _task(self, document_id: str):
        return self._activity.start(f"review:{document_id}", "Checking", "Checked", name_of(self._store, document_id), f"/reviews/{document_id}", "rows")

    def running(self, document_id: str) -> bool:
        return document_id in self._running

    def waiting(self, requirement_id: str) -> bool:
        return requirement_id in self._queued

    def blocked(self, document_id: str) -> str | None:
        return self._blocked.get(document_id)

    def error(self, requirement_id: str) -> str | None:
        return self._errors.get(requirement_id)

    def _work(self, document_id: str, review: ComplianceReview, only: Collection[str] | None) -> None:
        waiting: list[Requirement] = []
        task = self._task(document_id)
        try:
            wanted = [r for r in self._requirements(document_id) if only is None or r.id in only]
            waiting = [r for r in wanted if not self._store.finding(r.id)]
            self._queued |= {r.id for r in waiting}
            task.total = len(waiting)
            log.info("review %s: assessing %d rows, %d at a time", document_id[:8], len(waiting), self._workers)
            for result in assess_all(review.finding_for, waiting, self._workers):
                self._queued.discard(result.requirement.id)
                task.step(failed=bool(result.error))
                if result.error:  # one failed row does not stop the rest, and never passes as "not found"
                    self._errors[result.requirement.id] = result.error
                else:
                    self._errors.pop(result.requirement.id, None)
            task.finish()
            log.info("review %s: finished, %d of %d rows could not be assessed", document_id[:8], task.failed, len(waiting))
        except Exception as error:  # the run itself failed, not one row of it. A thread that dies silently looks like a run that never ends
            why = report(log, f"review {document_id[:8]} stopped", error)
            self._blocked[document_id] = f"The run stopped: {why}. Finished rows are kept. Press Run to go on."
            self._queued -= {r.id for r in waiting}
            task.stop(why)
        finally:
            self._running.discard(document_id)


def form_review(store: Store, library: Library, document_id: str, parts: Collection[str] = ()) -> ComplianceReview:
    """The reviewer for one form or one Guide, with the real models and that review's pinned policies."""
    if not os.environ.get("ANTHROPIC_API_KEY"):
        raise RuntimeError(NO_KEY)
    assessor = wiring.assessor(store, store.pins(document_id), parts)
    return ComplianceReview(QuestionnaireParser(), assessor, store, library)


def guide_reader(store: Store):
    """The reader for a Guide, with the real model."""
    if not os.environ.get("ANTHROPIC_API_KEY"):
        raise RuntimeError(NO_KEY)
    return wiring.guide_reader(store)
