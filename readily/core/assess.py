"""Judge one requirement against the policies.

Three steps. The model splits the requirement into claims. Each claim is searched for
separately, so every claim gets its own best passages; pinned policies are added whole. The model then offers a quote for
each claim; code checks the quotes and counts what survived. The model never names a verdict.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from readily import prompts
from readily.core.model import LanguageModel
from readily.core.search import Glossary, Retriever
from readily.core.verify import QuoteVerifier
from readily.domain import Citation, Claim, Finding, Passage, Requirement, Verdict

if TYPE_CHECKING:
    from readily.core.decide import ClaimReviewer

NEAR_MISS_CHARS = 400


@dataclass(frozen=True)
class DraftClaims:
    claims: tuple[str, ...]


@dataclass(frozen=True)
class DraftClaim:
    claim: int  # the number of the claim this answers, counting from 1
    evidence: Citation | None = None
    conflict: Citation | None = None


@dataclass(frozen=True)
class Draft:
    claims: tuple[DraftClaim, ...]
    rationale: str = ""
    term_questions: tuple[str, ...] = ()


class Assessor:
    def __init__(
        self,
        retriever: Retriever,
        model: LanguageModel,
        verifier: QuoteVerifier,
        glossary: Glossary,
        per_claim: int = 4,
        max_passages: int = 16,
        pinned: Sequence[Passage] = (),
        reviewers: Sequence[ClaimReviewer] = (),
    ):
        self._retriever = retriever
        self._model = model
        self._verifier = verifier
        self._glossary = glossary
        self._per_claim = per_claim
        self._max_passages = max_passages
        self._pinned = tuple(pinned)  # read whole for every requirement; see PinnedPolicies
        self._reviewers = tuple(reviewers)  # optional: each looks again at the claims of the first reading

    @property
    def produced_by(self) -> str:
        """Everything that shapes an answer: the model, the prompts, the search, the pinned revisions, the reviewers.

        Recorded on each finding, so a stored answer can be told apart from one this set-up would give.
        """
        search = getattr(self._retriever, "name", "")
        pinned = " ".join(sorted({passage.document_id[:8] for passage in self._pinned}))
        parts = [self._model.name, f"prompts {prompts.VERSION}", search, f"pinned {pinned}" if pinned else "", *(r.name for r in self._reviewers)]
        return " / ".join(part for part in parts if part)

    def assess(self, requirement: Requirement) -> Finding:
        texts = self._model.ask(prompts.split(requirement), DraftClaims).claims
        if not texts:
            raise ValueError(f"requirement {requirement.id}: the model returned no claims")

        searched = self._passages_for([requirement.text, *texts])
        passages = [*self._pinned, *(p for p in searched if p not in self._pinned)]
        draft = self._model.ask(prompts.assess(requirement, texts, passages), Draft)
        # A claim the model did not answer is simply unproven: that can lower a verdict, never raise one.
        answers = {answer.claim: answer for answer in draft.claims}
        unanswered = DraftClaim(claim=0)
        claims = tuple(
            Claim(text, self._verifier.locate(answer.evidence), self._verifier.locate(answer.conflict)) for number, text in enumerate(texts, start=1) for answer in [answers.get(number, unanswered)]
        )
        for reviewer in self._reviewers:
            claims = reviewer.review(requirement, claims, passages)
        fully_proven = all(claim.evidence for claim in claims)
        return Finding(
            requirement_id=requirement.id,
            verdict=settle(claims),
            claims=claims,
            rationale=draft.rationale,
            near_misses=() if fully_proven else tuple(_cite(p) for p in searched[:3]),
            term_questions=draft.term_questions,
            produced_by=self.produced_by,
        )

    def _passages_for(self, queries: Sequence[str]) -> list[Passage]:
        """The best passages for each query, taken in turn so no query crowds out another."""
        ranked = [self._retriever.search(self._glossary.expand(query), self._per_claim) for query in queries]
        merged: dict[Passage, None] = {}
        for rank in range(self._per_claim):
            for results in ranked:
                if rank < len(results):
                    merged.setdefault(results[rank])
        return list(merged)[: self._max_passages]


def settle(claims: Sequence[Claim]) -> Verdict:
    """The verdict is arithmetic on proven quotes, never an opinion.

    A conflict counts only when it is a proven quote that contradicts one named claim.
    """
    if any(claim.conflict for claim in claims):
        return Verdict.CONFLICT
    proven = sum(1 for claim in claims if claim.evidence)
    if proven == 0:
        return Verdict.NOT_FOUND
    return Verdict.MET if proven == len(claims) else Verdict.PARTIAL


def _cite(passage: Passage) -> Citation:
    return Citation(passage.document_id, passage.page, passage.text[:NEAR_MISS_CHARS])
