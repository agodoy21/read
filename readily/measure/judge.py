"""A second reader for answers that have no label.

The judge is the same kind of model as the tool, so it is not an answer key. It earns its place
by reading more than the tool was shown: the whole text of the policies an answer relies on.
Its opinion is a prompt for a person to look, and a "too strict" opinion counts only when the
passage it points at is found on the page by code.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from enum import StrEnum

from readily import prompts
from readily.core.decide import ClaimScorer, Cutoffs
from readily.core.model import LanguageModel
from readily.core.search import KeywordRetriever, likely_policies
from readily.core.verify import QuoteVerifier
from readily.domain import Citation, Finding, Passage, Requirement
from readily.infra.store import Store
from readily.measure.stats import NAMES


class Ruling(StrEnum):
    """What a second reader may say. The values match Outcome's, so the two compare equal."""

    AGREE = "agree"
    TOO_GENEROUS = "too_generous"
    TOO_STRICT = "too_strict"


@dataclass(frozen=True)
class Opinion:
    outcome: Ruling  # typed, so the reply's schema allows nothing else
    reason: str = ""
    missed: Citation | None = None  # for too_strict: the passage that states what the tool called unproven


def reading_for(store: Store, questions: Sequence[Requirement]) -> Callable[[Finding], list[Passage]]:
    """What a second reader is shown for one answer: the whole of the policy most questions point at,
    and the whole of every policy the answer quotes. One rule, so every second reader judges on the same text."""
    votes = likely_policies((question.text for question in questions), KeywordRetriever(store))
    main = [document_id for document_id, _ in votes.most_common(1)]

    def read(finding: Finding) -> list[Passage]:
        return [passage for document_id in dict.fromkeys([*main, *finding.cited_documents]) for passage in store.passages_of(document_id)]

    return read


class ModelJudge:
    def __init__(self, model: LanguageModel, verifier: QuoteVerifier, read: Callable[[Finding], Sequence[Passage]]):
        self._model = model
        self._verifier = verifier
        self._read = read  # the policy text to put in front of the judge for one finding

    def judge(self, requirement: Requirement, finding: Finding) -> Opinion:
        opinion = self._model.ask(prompts.judge(requirement, describe(finding), self._read(finding)), Opinion)
        if opinion.outcome != Ruling.TOO_STRICT:
            return replace(opinion, missed=None)
        found = self._verifier.locate(opinion.missed)
        if found is None:  # it could not show where: an unproven complaint is not counted
            return Opinion(Ruling.AGREE, f"The judge said too strict but its quote is not on the page. It said: {opinion.reason}")
        return replace(opinion, missed=found)


def describe(finding: Finding) -> str:
    """The tool's answer in plain words, for the judge to check."""
    lines = [f"Verdict: {NAMES[finding.verdict]}"]
    for number, claim in enumerate(finding.claims, start=1):
        if claim.evidence:
            e = claim.evidence
            lines.append(f'{number}. {claim.text}\n   PROVEN by [document_id: {e.document_id} | page: {e.page}] "{e.quote}"')
        else:
            lines.append(f"{number}. {claim.text}\n   NOT PROVEN")
        if claim.conflict:
            c = claim.conflict
            lines.append(f'   CONFLICT reported: [document_id: {c.document_id} | page: {c.page}] "{c.quote}"')
    return "\n".join(lines)


class DecisionJudge:
    """A second reader of a different kind from the one being judged: a decision model.

    It doubts a proven claim whose quote it rates as unlikely to state it, and it points at a
    sentence it rates as very likely to state a claim the tool left unproven.
    """

    def __init__(
        self,
        scorer: ClaimScorer,
        verifier: QuoteVerifier,
        read: Callable[[Finding], Sequence[Passage]],
        cutoffs: Cutoffs = Cutoffs(),
        doubt: float = 0.15,
        sure: float = 0.7,
    ):
        self._scorer = scorer
        self._verifier = verifier
        self._read = read
        self._doubt = doubt  # a quote rated below this is doubted
        self._sure = max(sure, cutoffs.likely)  # a sentence rated at or above this is a miss worth reporting

    def judge(self, requirement: Requirement, finding: Finding) -> Opinion:
        for number, claim in enumerate(finding.claims, start=1):
            if claim.evidence and (chance := self._scorer.rate(claim.text, claim.evidence.quote)) < self._doubt:
                return Opinion(Ruling.TOO_GENEROUS, f"Claim {number}: its quote was rated {chance:.0%} likely to state it.")
        passages = self._read(finding)
        for number, claim in enumerate(finding.claims, start=1):
            found = [] if claim.evidence else self._scorer.best(claim.text, passages)
            if found and found[0].chance >= self._sure and (missed := self._verifier.locate(found[0].sentence)):
                return Opinion(Ruling.TOO_STRICT, f"Claim {number}: a sentence was rated {found[0].chance:.0%} likely to state it.", missed)
        return Opinion(Ruling.AGREE, "No quote was doubted and no unproven claim has a very likely sentence.")
