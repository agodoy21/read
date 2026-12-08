"""Tag each sentence once, when a document is loaded.

A decision model answers a few fixed yes-or-no questions about a sentence. The answers are kept
by the sentence's own text, so an unchanged policy is never tagged twice and a revised one pays
only for its new sentences.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from readily.core.decide import DecisionModel, sentence_key
from readily.core.ingest import sentences
from readily.domain import Citation, Passage, Tags
from readily.infra.store import Store

POLICY_QUESTIONS = (
    "Does this sentence commit the health plan to do something?",
    "Does this sentence set a number, a deadline or a frequency?",
    "Does this sentence place a duty on a provider and not on the health plan?",
)
GUIDE_QUESTIONS = (
    "Does this sentence oblige someone to do something?",
    "Is the one obliged a managed care plan?",
    "Is it a firm requirement (must, shall, is required) and not a recommendation or a permission?",
)


class SentenceTagger:
    """Tags the sentences of policy passages, and remembers them."""

    def __init__(self, model: DecisionModel, store: Store, workers: int = 8):
        self._model = model
        self._store = store
        self._workers = workers

    def tag(self, passages: Iterable[Passage]) -> int:
        """Tag every sentence not tagged before. Returns how many were new."""
        new = list(dict.fromkeys(s for p in passages for s in sentences(p.text) if self._store.tags(sentence_key(s)) is None))
        with ThreadPoolExecutor(self._workers) as pool:
            for sentence, rated in zip(new, pool.map(lambda s: self._model.answers(s, POLICY_QUESTIONS), new), strict=True):
                self._store.keep_tags(sentence_key(sentence), Tags(*rated))
        return len(new)

    def of(self, sentence: str) -> Tags | None:
        return self._store.tags(sentence_key(sentence))


@dataclass(frozen=True)
class GuideSentence:
    where: Citation
    obliges: float
    on_plan: float
    firm: float

    @property
    def is_plan_obligation(self) -> bool:
        return self.obliges >= 0.5 and self.on_plan >= 0.5


def guide_sentences(passages: Sequence[Passage], model: DecisionModel, workers: int = 8) -> list[GuideSentence]:
    """Every sentence of a Guide, rated as an obligation, on whom, and how firm. No word matching."""
    pairs = [(sentence, passage) for passage in passages for sentence in sentences(passage.text)]
    with ThreadPoolExecutor(workers) as pool:
        rated = pool.map(lambda pair: model.answers(pair[0], GUIDE_QUESTIONS), pairs)
        return [GuideSentence(Citation(p.document_id, p.page, s), *r) for (s, p), r in zip(pairs, rated, strict=True)]
