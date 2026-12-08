"""Run a whole source document, reusing what the analyst has already decided when that is safe."""

from __future__ import annotations

import logging
from collections.abc import Callable, Collection, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from readily.core.assess import Assessor
from readily.core.library import Library
from readily.core.sources import Extraction, RequirementSource
from readily.domain import Document, Finding, Requirement, Verdict
from readily.errors import report
from readily.infra.store import Store

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Assessed:
    """One requirement after its turn: its finding, or why there is none."""

    requirement: Requirement
    finding: Finding | None
    error: str = ""  # set exactly when the finding is missing; never to be read as "not found"


def assess_all(assess: Callable[[Requirement], Finding], requirements: Sequence[Requirement], workers: int = 1) -> Iterator[Assessed]:
    """Assess many requirements, several at once, and hand each back in order as it is ready.

    One that fails is reported and does not stop the rest. The caller's own thread receives the
    results, so that is where progress is counted and printed.
    """

    def one(requirement: Requirement) -> Assessed:
        try:
            return Assessed(requirement, assess(requirement))
        except Exception as error:  # a failed requirement is a result too, and never an answer
            return Assessed(requirement, None, report(log, f"could not assess {requirement.label or requirement.id}", error))

    with ThreadPoolExecutor(workers) as pool:
        yield from pool.map(one, requirements)


class ComplianceReview:
    def __init__(self, source: RequirementSource, assessor: Assessor, store: Store, library: Library):
        self._source = source
        self._assessor = assessor
        self._store = store
        self._library = library

    def run(self, document: Document, only: Collection[str] | None = None) -> Iterator[tuple[Requirement, Finding]]:
        """Yield each requirement with its finding as it is ready.

        `only` restricts the run to requirements with those labels, such as {"Q10", "Q31"}.
        """
        extraction = self._source.requirements(document)
        self._store.save_extraction(document.id, extraction)
        for requirement in extraction.requirements:
            if only is None or requirement.label in only:
                yield requirement, self.finding_for(requirement)

    def extraction(self, document: Document) -> Extraction | None:
        return self._store.extraction(document.id, Extraction)

    def finding_for(self, requirement: Requirement) -> Finding:
        """The finding for one requirement: a decided one that still holds, or a fresh assessment. Saved either way."""
        finding = self._reusable(requirement) or self._assessor.assess(requirement)
        self._store.save_finding(finding, self._library.state())
        return finding

    def _reusable(self, requirement: Requirement) -> Finding | None:
        """A decided finding, if nothing it rests on has changed.

        A requirement's id is a hash of its text, so a stored finding always matches the wording.
        What can change underneath it is the library:
        - quotes rest on the revisions they cite, which must all still be current;
        - "not found" rests on the whole library, which must be exactly as it was.
        """
        stored = self._store.finding(requirement.id)
        if stored is None or not self._store.decisions(requirement.id):
            return None
        finding, library_state = stored
        if not all(self._library.is_current(document_id) for document_id in finding.cited_documents):
            return None
        unproven = finding.verdict in (Verdict.NOT_FOUND, Verdict.PARTIAL)
        if unproven and library_state != self._library.state():
            return None
        return finding
