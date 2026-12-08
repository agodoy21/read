"""The data every other module passes around. Frozen, and identified by content."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum


class Verdict(StrEnum):
    MET = "met"
    PARTIAL = "partial"
    NOT_FOUND = "not_found"
    CONFLICT = "conflict"


@dataclass(frozen=True)
class PolicyHeader:
    number: str  # "GG.1503"
    title: str
    programs: frozenset[str]  # {"Medi-Cal", "OneCare"}; empty when the header does not say
    revised: date


@dataclass(frozen=True)
class Document:
    id: str  # SHA-256 of the file's bytes: one exact revision
    name: str
    pages: tuple[str, ...]  # raw page text; index 0 is page 1
    policy: PolicyHeader | None = None  # set for policies only

    def page(self, number: int) -> str | None:
        return self.pages[number - 1] if 1 <= number <= len(self.pages) else None


@dataclass(frozen=True)
class Passage:
    document_id: str
    page: int
    section: str  # "POLICY", "PROCEDURE", or a Guide heading
    text: str  # running headers removed


@dataclass(frozen=True)
class Citation:
    document_id: str
    page: int
    quote: str


@dataclass(frozen=True)
class Requirement:
    id: str  # hash of the source document id and the normalised text
    text: str
    actor: str  # "plan", "DHCS", "provider", ...
    source: Citation
    label: str = ""  # "Q12" on a form
    reference: str = ""  # "APL 25-008, page 2" on a form


@dataclass(frozen=True)
class Claim:
    text: str
    evidence: Citation | None  # None means nothing was proven
    conflict: Citation | None = None  # policy text that cannot be true together with this claim


@dataclass(frozen=True)
class Finding:
    requirement_id: str
    verdict: Verdict
    claims: tuple[Claim, ...]
    rationale: str
    near_misses: tuple[Citation, ...] = ()
    term_questions: tuple[str, ...] = ()
    produced_by: str = ""  # model name and prompt version

    @property
    def cited_documents(self) -> frozenset[str]:
        cited = [c for claim in self.claims for c in (claim.evidence, claim.conflict) if c]
        return frozenset(citation.document_id for citation in cited)


@dataclass(frozen=True)
class Decision:
    requirement_id: str
    verdict: Verdict
    note: str
    decided_at: datetime
