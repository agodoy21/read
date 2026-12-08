"""One requirement with what the tool found and what she decided: the unit every list, count and export is made of."""

from __future__ import annotations

from dataclasses import dataclass

from readily.domain import Citation, Decision, Finding, Requirement, Verdict
from readily.infra.store import Store

# The tool never says "compliant". It says what it found; the analyst decides.
LABELS = {
    Verdict.MET: "Evidence found",
    Verdict.PARTIAL: "Partly found",
    Verdict.NOT_FOUND: "Not found",
    Verdict.CONFLICT: "Conflict",
}
NOT_RUN = "Not run yet"


@dataclass(frozen=True)
class Answer:
    requirement: Requirement
    finding: Finding | None
    decisions: tuple[Decision, ...]  # oldest first; the last one is in force

    @property
    def decided(self) -> bool:
        return bool(self.decisions)

    @property
    def verdict(self) -> Verdict | None:
        """Her last decision if she has made one, otherwise what the tool found."""
        if self.decisions:
            return self.decisions[-1].verdict
        return self.finding.verdict if self.finding else None

    @property
    def status(self) -> str:
        return LABELS[self.verdict] if self.verdict else NOT_RUN


def cite(store: Store, citation: Citation) -> str:
    """ "GG.1503, page 3" """
    document = store.document(citation.document_id)
    name = document.policy.number if document and document.policy else document.name if document else "unknown"
    return f"{name}, page {citation.page}"
