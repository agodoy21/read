"""Where the objects are put together. Commands and the web pages build their reviewer here, so they cannot drift."""

from __future__ import annotations

import json
import os
from collections.abc import Collection
from pathlib import Path

from readily.config import SETTINGS, Settings
from readily.core.assess import Assessor
from readily.core.decide import ClaimScorer, ConflictProbe, Cutoffs, DecisionModel, ModelDecisions, RankedRetriever, SecondLook
from readily.core.ingest import Sectioner
from readily.core.search import Glossary, KeywordRetriever, PinnedPolicies
from readily.core.sources import GuideExtractor
from readily.core.verify import QuoteVerifier
from readily.infra.claude import ClaudeModel
from readily.infra.jev import JevModel
from readily.infra.store import Store

PARTS = ("rank", "second", "conflict")  # the uses of the decision model; each can be switched on alone
CUTOFFS = Path("data/eval/cutoffs.json")


def writer(settings: Settings = SETTINGS) -> ClaudeModel:
    """The writing model, as the settings name it."""
    choice = settings.writer
    return ClaudeModel(choice.name, choice.effort, choice.max_tokens)


def decision_model(settings: Settings = SETTINGS) -> DecisionModel:
    """Jev when its key is set; otherwise the writing model stands in, asked for numbers at low effort."""
    if os.environ.get("TYPESAFE_API_KEY"):
        return JevModel(settings.decider.name, settings.decider.workers)
    return ModelDecisions(ClaudeModel(settings.writer.name, settings.writer.stand_in_effort, settings.writer.max_tokens))


def cutoffs() -> Cutoffs:
    """The cut-offs `calibrate` saved, or the defaults."""
    return Cutoffs(**json.loads(CUTOFFS.read_text())) if CUTOFFS.exists() else Cutoffs()


def parts_from(text: str | None) -> tuple[str, ...]:
    """ "second,rank" -> ("second", "rank"). Raises on a name that is not a part."""
    wanted = tuple(part.strip() for part in (text or "").split(",") if part.strip())
    if unknown := [part for part in wanted if part not in PARTS]:
        raise ValueError(f"not a part of the decision model: {', '.join(unknown)} (choose from {', '.join(PARTS)})")
    return wanted


def assessor(store: Store, pins: Collection[str] = (), parts: Collection[str] = ()) -> Assessor:
    """The assessor with the real models. `parts` switches on uses of the decision model; none is the plain tool."""
    writing, verifier = writer(), QuoteVerifier(store.document)
    retriever, reviewers = KeywordRetriever(store), []
    if parts:
        scorer, cuts = ClaimScorer(decision_model(), store), cutoffs()
        if "rank" in parts:
            retriever = RankedRetriever(retriever, scorer)
        if "second" in parts:
            reviewers.append(SecondLook(scorer, writing, verifier, cuts))
        if "conflict" in parts:
            reviewers.append(ConflictProbe(scorer, writing, verifier, cuts))
    pinned = PinnedPolicies(store, pins).passages()
    return Assessor(retriever, writing, verifier, Glossary(store), pinned=pinned, reviewers=reviewers)


def guide_reader(store: Store, settings: Settings = SETTINGS) -> GuideExtractor:
    """Reads a Guide into obligations with the writing model, several passages at once."""
    return GuideExtractor(writer(settings), Sectioner(), QuoteVerifier(store.document), settings.review_workers)
