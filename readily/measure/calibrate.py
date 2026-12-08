"""Do the sentences the answer key accepts rate higher than random ones from the same policy?

This is the check under every use of the decision model, and where its cut-offs come from. For each
labelled question, its accepted quotes and three times as many random sentences are rated against
every claim the stored answer left unproven. A sentence keeps its best rating.
"""

from __future__ import annotations

import random
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

from readily.core.decide import STATES, Cutoffs, DecisionModel, fit
from readily.core.ingest import sentences
from readily.domain import Requirement
from readily.errors import ReadilyError
from readily.infra.store import Store


class NothingToCalibrate(ReadilyError):
    """One of the two groups is empty, so no cut-off can be read off. The message says which, and what to do."""


@dataclass(frozen=True)
class Calibration:
    accepted: tuple[float, ...]  # how each sentence the answer key accepts was rated
    others: tuple[float, ...]  # how random sentences from the same policies were rated
    cutoffs: Cutoffs

    def describe(self) -> str:
        def line(name: str, group: Sequence[float]) -> str:
            share = lambda cut: f"{sum(c >= cut for c in group) / len(group):.0%}"  # noqa: E731
            return f"{name} {len(group)}: mean {sum(group) / len(group):.2f}, at or above 0.7: {share(0.7)}, at or above 0.35: {share(0.35)}"

        return "\n".join(
            [
                line("accepted sentences", self.accepted),
                line("random sentences  ", self.others),
                f"cut-offs read off these: likely {self.cutoffs.likely:.2f}, related {self.cutoffs.related:.2f}",
            ]
        )


def calibrate(
    store: Store,
    questions: Sequence[Requirement],
    accepted: Mapping[str, Sequence[tuple[str, str]]],
    model: DecisionModel,
    progress: Callable[[str], None] = lambda line: None,
) -> Calibration:
    """Rate accepted and random sentences with the decision model and fit the cut-offs. `accepted` maps a question to its (policy, quote) pairs."""
    by_label, dice, rated = {question.label: question for question in questions}, random.Random(7), []
    for done, (label, places) in enumerate(accepted.items(), start=1):
        stored = store.finding(by_label[label].id) if label in by_label else None
        unproven = [claim.text for claim in stored[0].claims if not claim.evidence] if stored else []
        if not unproven:
            continue
        progress(f"rating {done} of {len(accepted)}")
        quotes = [quote for _, quote in places]
        pool = [
            sentence
            for number in dict.fromkeys(policy for policy, _ in places)
            for passage in store.passages_of(store.current_revision(number).id)
            for sentence in sentences(passage.text)
            if not any(sentence in quote or quote in sentence for quote in quotes)
        ]
        texts = quotes + dice.sample(pool, min(len(pool), 3 * len(quotes)))
        best = [0.0] * len(texts)
        for claim in unproven:
            best = [max(old, new) for old, new in zip(best, model.chances(STATES.format(claim), texts), strict=True)]
        rated += [(chance, position < len(quotes)) for position, chance in enumerate(best)]

    yes, no = tuple(c for c, ok in rated if ok), tuple(c for c, ok in rated if not ok)
    if not yes:
        raise NothingToCalibrate("no accepted sentence could be rated: no labelled question has a stored answer with an unproven claim. Run `stats` on the form first.")
    if not no:
        raise NothingToCalibrate("no random sentence was rated to compare with: the policies the answer key names hold no other sentences.")
    return Calibration(yes, no, fit(rated))
