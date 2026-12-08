"""A decision model: it does not write, it rates how likely the answer to a yes-or-no question is.

It gives the tool two things it lacks: a way to look at single sentences, and a number for how
close each one is. It only ranks and flags. Evidence is still a quote from the writing model that
code finds on the page, and the verdict is still a count.

    DecisionModel -> ClaimScorer -> RankedRetriever   finds sentences in other policies
                                 -> SecondLook        looks again at one claim and one sentence
                                 -> ConflictProbe     looks for a different number

The real decision model is `readily.infra.jev`.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from typing import Protocol

from readily import prompts
from readily.core.ingest import sentences
from readily.core.model import LanguageModel
from readily.core.search import Retriever
from readily.core.verify import QuoteVerifier
from readily.domain import Citation, Claim, Closest, Passage, Requirement
from readily.errors import ReadilyError
from readily.infra.store import Store

STATES = "Does this sentence state that: {}?"
DIFFERS = "Does this sentence set a different number, deadline or frequency for the same thing as: {}?"
COMMITS_NOTHING = 0.2  # a tagged sentence rated below this commits the plan to nothing and is not rated again


class DecisionModel(Protocol):
    name: str

    def answers(self, text: str, questions: Sequence[str]) -> list[float]:
        """For one text, how likely the answer to each yes-or-no question is yes, from 0 to 1."""

    def chances(self, question: str, texts: Sequence[str]) -> list[float]:
        """For one question, how likely the answer is yes for each text."""


class DecisionError(ReadilyError):
    """The decision model could not give a usable answer. The message says why."""


@dataclass(frozen=True)
class Chances:
    values: tuple[float, ...]


class ModelDecisions:
    """A stopgap decision model: the writing model, asked for a number per sentence.

    Slow and dear beside a model built for the job. It lets the idea be tried with no second key.
    """

    def __init__(self, model: LanguageModel, batch: int = 50):
        self.name = f"decisions by {model.name}"
        self._model = model
        self._batch = batch

    def chances(self, question: str, texts: Sequence[str]) -> list[float]:
        rated: list[float] = []
        for start in range(0, len(texts), self._batch):
            part = texts[start : start + self._batch]
            values = self._model.ask(prompts.chances(question, part), Chances).values
            if len(values) != len(part):
                raise DecisionError(f"asked about {len(part)} sentences, got {len(values)} numbers")
            rated += [min(1.0, max(0.0, value)) for value in values]
        return rated

    def answers(self, text: str, questions: Sequence[str]) -> list[float]:
        return [self.chances(question, [text])[0] for question in questions]


@dataclass(frozen=True)
class Scored:
    chance: float
    sentence: Citation  # the document, the page, and the sentence exactly as the policy has it
    passage: Passage  # where the sentence sits


@dataclass(frozen=True)
class Cutoffs:
    likely: float = 0.7  # at or above: the writing model is asked about this sentence alone
    related: float = 0.35  # at or above: shown as the closest statement


class ClaimScorer:
    """Rates the sentences of some passages against one claim. The only class that asks the decision model."""

    def __init__(self, model: DecisionModel, memory: Store, shortlist: int = 40):
        self._model = model
        self._memory = memory
        self._shortlist = shortlist

    def best(
        self,
        claim: str,
        passages: Sequence[Passage],
        keep: int = 1,
        question: str = STATES,
        only: Callable[[str], bool] | None = None,
    ) -> list[Scored]:
        """The sentences most likely to answer yes for the claim, best first. `only` narrows which are rated."""
        candidates = self._candidates(claim, passages, only)
        chances = self._chances(question.format(claim), [sentence for sentence, _ in candidates])
        scored = [Scored(c, Citation(p.document_id, p.page, s), p) for c, (s, p) in zip(chances, candidates, strict=True)]
        return sorted(scored, key=lambda item: item.chance, reverse=True)[:keep]

    def rate(self, claim: str, text: str) -> float:
        """How likely it is that `text` states the claim."""
        return self._chances(STATES.format(claim), [text])[0]

    def _candidates(self, claim: str, passages: Sequence[Passage], only: Callable[[str], bool] | None) -> list[tuple[str, Passage]]:
        """The sentences sharing most words with the claim, so one claim costs one question.

        A sentence that was tagged at load as committing the plan to nothing is left out.
        """
        wanted = _stems(claim)
        pairs = [(sentence, passage) for passage in passages for sentence in sentences(passage.text) if (only is None or only(sentence)) and self._may_commit(sentence)]
        return sorted(pairs, key=lambda pair: len(wanted & _stems(pair[0])), reverse=True)[: self._shortlist]

    def _may_commit(self, sentence: str) -> bool:
        tags = self._memory.tags(sentence_key(sentence))
        return tags is None or tags.commits >= COMMITS_NOTHING

    def _chances(self, question: str, texts: Sequence[str]) -> list[float]:
        """Asked once, remembered for good: a rerun costs nothing and gives the same numbers."""
        keys = [hashlib.sha256(f"{self._model.name}\n{question}\n{text}".encode()).hexdigest() for text in texts]
        unknown = {key: text for key, text in zip(keys, texts, strict=True) if self._memory.chance(key) is None}
        if unknown:
            for key, chance in zip(unknown, self._model.chances(question, list(unknown.values())), strict=True):
                self._memory.keep_chance(key, chance)
        return [self._memory.chance(key) for key in keys]


def sentence_key(sentence: str) -> str:
    return hashlib.sha256(sentence.encode()).hexdigest()


def _stems(text: str) -> set[str]:
    """Words cut to five letters, so 'notify' and 'notification' count as the same."""
    return {word[:5] for word in re.findall(r"[a-z0-9]+", text.lower()) if len(word) > 3}


class RankedRetriever:
    """Search wide by keyword, then keep the passages whose best sentence a decision model rates highest."""

    name = "ranked search"  # recorded on each finding it helped produce

    def __init__(self, inner: Retriever, scorer: ClaimScorer, wide: int = 40):
        self._inner = inner
        self._scorer = scorer
        self._wide = wide

    def search(self, query: str, limit: int) -> list[Passage]:
        candidates = self._inner.search(query, self._wide)
        return sorted(candidates, key=self._best_chance(query), reverse=True)[:limit]

    def _best_chance(self, query: str) -> Callable[[Passage], float]:
        """A passage is as good as its best sentence."""
        return lambda passage: max((s.chance for s in self._scorer.best(query, [passage])), default=0.0)


class ClaimReviewer(Protocol):
    """Something that looks again at the claims of a first reading. It may add proof; it never removes any."""

    name: str

    def review(self, requirement: Requirement, claims: Sequence[Claim], passages: Sequence[Passage]) -> tuple[Claim, ...]: ...


@dataclass(frozen=True)
class Look:
    evidence: Citation | None = None
    reason: str = ""


class SecondLook:
    """Looks again at each claim left unproven: one claim, one sentence, on their own.

    A first reading judges many claims against many passages at once, and errs towards "no".
    Here the best-rated sentence is put back in front of the writing model alone. If it then
    offers a quote that code finds on the page, the claim is proven by the usual rule.
    Otherwise the sentence is kept as the closest statement, for a person to look at.
    """

    name = "second look"

    def __init__(self, scorer: ClaimScorer, model: LanguageModel, verifier: QuoteVerifier, cutoffs: Cutoffs = Cutoffs()):
        self._scorer = scorer
        self._model = model
        self._verifier = verifier
        self._cutoffs = cutoffs

    def review(self, requirement: Requirement, claims: Sequence[Claim], passages: Sequence[Passage]) -> tuple[Claim, ...]:
        return tuple(claim if claim.evidence else self._look_again(requirement, claim, passages) for claim in claims)

    def _look_again(self, requirement: Requirement, claim: Claim, passages: Sequence[Passage]) -> Claim:
        found = self._scorer.best(claim.text, passages)
        if not found or found[0].chance < self._cutoffs.related:
            return claim
        best = found[0]
        closest = Closest(best.sentence, best.chance)
        if best.chance < self._cutoffs.likely:
            return replace(claim, closest=closest)
        look = self._model.ask(prompts.second_look(requirement, claim.text, best.passage, best.sentence.quote), Look)
        proven = self._verifier.locate(look.evidence)
        return replace(claim, evidence=proven, closest=None if proven else replace(closest, why=look.reason))


# A number, a period or a time limit: what a questionnaire asks about exactly.
MEASURE = re.compile(r"\d|\b(?:hour|day|week|month|year|annual|daily|immediate|business|calendar)\w*", re.I)


class ConflictProbe:
    """For a claim that holds a number or a deadline: does the policy set a different one for the same thing?

    Only sentences that themselves hold a number or a time word are rated. A likely one is put to the
    writing model with the claim. It is a conflict only if the model quotes it and code finds the quote.
    """

    name = "conflict check"

    def __init__(self, scorer: ClaimScorer, model: LanguageModel, verifier: QuoteVerifier, cutoffs: Cutoffs = Cutoffs()):
        self._scorer = scorer
        self._model = model
        self._verifier = verifier
        self._cutoffs = cutoffs

    def review(self, requirement: Requirement, claims: Sequence[Claim], passages: Sequence[Passage]) -> tuple[Claim, ...]:
        return tuple(self._probe(requirement, claim, passages) if not claim.conflict and MEASURE.search(claim.text) else claim for claim in claims)

    def _probe(self, requirement: Requirement, claim: Claim, passages: Sequence[Passage]) -> Claim:
        found = self._scorer.best(claim.text, passages, question=DIFFERS, only=lambda s: bool(MEASURE.search(s)))
        if not found or found[0].chance < self._cutoffs.likely:
            return claim
        best = found[0]
        look = self._model.ask(prompts.conflict_look(requirement, claim.text, best.passage, best.sentence.quote), Look)
        proven = self._verifier.locate(look.evidence)
        return replace(claim, conflict=proven) if proven else claim


def fit(scored: Sequence[tuple[float, bool]], sure: float = 0.9) -> Cutoffs:
    """Cut-offs from rated sentences, each paired with whether the answer key accepts it.

    `likely` is the lowest chance at or above which `sure` of the sentences are accepted;
    `related` is the lowest at or above which half are.
    """

    def lowest(share: float) -> float:
        best = 1.0
        for cut in sorted({chance for chance, _ in scored}, reverse=True):
            above = [accepted for chance, accepted in scored if chance >= cut]
            if sum(above) / len(above) >= share:
                best = cut
        return best

    return Cutoffs(likely=lowest(sure), related=lowest(0.5))
