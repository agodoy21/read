"""A second reader for answers that have no label.

The judge is the same kind of model as the tool, so it is not an answer key. It earns its place
by reading more than the tool was shown: the whole text of the policies an answer relies on.
Its opinion is a prompt for a person to look, and a "too strict" opinion counts only when the
passage it points at is found on the page by code.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace

from readily import prompts
from readily.domain import Citation, Finding, Passage, Requirement
from readily.evaluate import Outcome
from readily.model import LanguageModel
from readily.stats import NAMES
from readily.verify import QuoteVerifier


@dataclass(frozen=True)
class Opinion:
    outcome: str  # an Outcome value: agree, too_generous or too_strict
    reason: str = ""
    missed: Citation | None = None  # for too_strict: the passage that states what the tool called unproven


class ModelJudge:
    def __init__(self, model: LanguageModel, verifier: QuoteVerifier, read: Callable[[Finding], Sequence[Passage]]):
        self._model = model
        self._verifier = verifier
        self._read = read  # the policy text to put in front of the judge for one finding

    def judge(self, requirement: Requirement, finding: Finding) -> Opinion:
        opinion = self._model.ask(prompts.judge(requirement, describe(finding), self._read(finding)), Opinion)
        if opinion.outcome not in (Outcome.AGREE, Outcome.TOO_GENEROUS, Outcome.TOO_STRICT):
            raise ValueError(f"the judge answered {opinion.outcome!r}")
        if opinion.outcome != Outcome.TOO_STRICT:
            return replace(opinion, missed=None)
        found = self._verifier.locate(opinion.missed)
        if found is None:  # it could not show where: an unproven complaint is not counted
            return Opinion(Outcome.AGREE, f"The judge said too strict but its quote is not on the page. It said: {opinion.reason}")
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
