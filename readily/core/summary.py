"""What a review comes to: what she decided, what stands out in it, and what is left to do.

A summary is not the list of decided rows again. It answers the questions she has once the deciding is
under way: where do I differ from the tool, which of my decisions have nothing on file behind them,
what do the policy owners now have to do, which policies carried the answers, and what is left.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass

from readily.core.answers import Answer
from readily.core.gaps import to_do
from readily.domain import Document, Verdict
from readily.infra.store import Store

# How much each verdict claims. A decision that claims more than the tool proved should have a sentence behind it.
_CLAIMS = {Verdict.NOT_FOUND: 0, Verdict.CONFLICT: 0, Verdict.PARTIAL: 1, Verdict.MET: 2}
UNASSESSED = "unassessed"


@dataclass(frozen=True)
class Summary:
    total: int
    decided: tuple[Answer, ...]
    by_decision: Counter[Verdict]  # how many she decided each way
    changed: tuple[Answer, ...]  # decided differently from what the tool found
    on_her_word: tuple[Answer, ...]  # decided for more than the tool proved, or as a conflict, with no sentence of hers on file
    to_do: tuple[tuple[str, str, int], ...]  # (action, policy, rows) for the policy owners
    answered_by: tuple[tuple[Document, int], ...]  # the policies her evidence came from, with how many answers each carried
    left: Counter[str]  # the rows not yet decided, by what the tool found; a verdict's value, or UNASSESSED

    @property
    def undecided(self) -> int:
        return self.total - len(self.decided)


def differs(answer: Answer) -> bool:
    return answer.decided and answer.finding is not None and answer.verdict is not answer.finding.verdict


def rests_on_her_word(answer: Answer) -> bool:
    """She decided for more than the tool proved, or for a conflict it did not find, and gave no sentence that was found on a page."""
    if not differs(answer) or answer.decisions[-1].evidence:
        return False
    return answer.verdict is Verdict.CONFLICT or _CLAIMS[answer.verdict] > _CLAIMS[answer.finding.verdict]


def summarise(store: Store, answers: Sequence[Answer]) -> Summary:
    decided = tuple(a for a in answers if a.decided)
    carried: Counter[str] = Counter()
    for answer in decided:
        if answer.verdict in (Verdict.MET, Verdict.PARTIAL):
            hers = answer.decisions[-1].evidence
            carried.update({*(answer.finding.cited_documents if answer.finding else ()), *([hers.document_id] if hers else [])})  # once for each answer
    policies = [(store.document(document_id), count) for document_id, count in carried.most_common(5)]
    return Summary(
        total=len(answers),
        decided=decided,
        by_decision=Counter(a.verdict for a in decided),
        changed=tuple(a for a in decided if differs(a)),
        on_her_word=tuple(a for a in decided if rests_on_her_word(a)),
        to_do=tuple(to_do(store, answers)),
        answered_by=tuple((document, count) for document, count in policies if document and document.policy),
        left=Counter(a.finding.verdict.value if a.finding else UNASSESSED for a in answers if not a.decided),
    )
