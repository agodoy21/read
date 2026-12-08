"""Guides being read into obligations in the background."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from typing import Protocol

from readily.core.sources import Extraction
from readily.domain import Document
from readily.errors import ReadilyError, report, said
from readily.infra.store import Store
from readily.web.activity import Activity, name_of

log = logging.getLogger(__name__)


class GuideReader(Protocol):
    """What reads a Guide: all of it, or once more the passages that failed. It counts as it goes."""

    total: int
    done: int

    def requirements(self, document: Document) -> Extraction: ...
    def again(self, document: Document, earlier: Extraction) -> Extraction: ...


class Readings:
    """Guides being read into obligations in the background."""

    def __init__(self, store: Store, reader: Callable[[], GuideReader], activity: Activity | None = None):
        self._store = store
        self._reader = reader  # raises RuntimeError when it cannot be built, such as with no key
        self._activity = activity or Activity()  # where a reading says how far it has got, for every page to show
        self._running: dict[str, GuideReader] = {}
        self._stopped: dict[str, str] = {}

    def start(self, document_id: str) -> None:
        """Read the Guide, or, if it has been read, only the passages that could not be read."""
        if document_id in self._running:
            return
        try:
            reader = self._reader()
        except (RuntimeError, ReadilyError) as error:  # no key, or a model that cannot be set up
            self._stopped[document_id] = said(error)
            self._task(document_id).stop(said(error))
            log.warning("guide %s was not read: %s", document_id[:8], error)
            return
        self._stopped.pop(document_id, None)
        self._running[document_id] = reader
        threading.Thread(target=self._work, args=(document_id, reader), daemon=True).start()

    def _task(self, document_id: str, reader: GuideReader | None = None):
        watch = (lambda: (reader.done, reader.total)) if reader else None  # the reader counts its own passages
        return self._activity.start(f"reading:{document_id}", "Reading", "Read", name_of(self._store, document_id), f"/guides/{document_id}", "passages", watch)

    def running(self, document_id: str) -> bool:
        return document_id in self._running

    def progress(self, document_id: str) -> tuple[int, int]:
        """(passages finished, passages to read) for the reading under way."""
        reader = self._running.get(document_id)
        return (reader.done, reader.total) if reader else (0, 0)

    def stopped(self, document_id: str) -> str | None:
        """Why the last reading did not start, or why nothing was kept from it."""
        return self._stopped.get(document_id)

    def _work(self, document_id: str, reader: GuideReader) -> None:
        task = self._task(document_id, reader)
        try:
            document, earlier = self._store.document(document_id), self._store.extraction(document_id, Extraction)
            extraction = reader.again(document, earlier) if earlier else reader.requirements(document)
            failed = [section for section in extraction.sections if section.unread]
            if failed and len(failed) == len(extraction.sections):  # a reading with nothing read is not a reading
                self._stopped[document_id] = f"Nothing could be read: {failed[0].failure}. Nothing was kept. Press Read to try again once that is fixed."
                task.stop(f"Nothing could be read: {failed[0].failure}")
                log.warning("guide %s: none of %d passages could be read: %s", document_id[:8], len(failed), failed[0].failure)
            else:
                self._store.save_extraction(document_id, extraction)
                task.finish(failed=len(failed))
                log.info("guide %s: read, %d of %d passages could not be read", document_id[:8], len(failed), len(extraction.sections))
        except Exception as error:  # a failed passage is kept inside the reading; this is the whole reading failing
            why = report(log, f"guide {document_id[:8]}: the reading stopped", error)
            self._stopped[document_id] = f"The reading stopped: {why}. Nothing was kept. Press Read to try again."
            task.stop(why)
        finally:
            self._running.pop(document_id, None)
