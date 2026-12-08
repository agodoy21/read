"""Where the objects are put together. Commands and the web pages build their reviewer here, so they cannot drift."""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Collection
from pathlib import Path

from readily.config import CUTOFFS, SETTINGS, Settings
from readily.core.assess import Assessor
from readily.core.decide import ClaimScorer, ConflictProbe, Cutoffs, DecisionModel, ModelDecisions, RankedRetriever, SecondLook
from readily.core.ingest import POLICY_SECTIONS, Sectioner
from readily.core.library import Library
from readily.core.search import Glossary, KeywordRetriever, PinnedPolicies, SentenceRetriever
from readily.core.sources import GuideExtractor
from readily.core.verify import QuoteVerifier
from readily.infra.claude import ClaudeModel
from readily.infra.jev import JevModel
from readily.infra.store import Store

log = logging.getLogger(__name__)

DECIDES = ("rank", "second", "conflict")  # the uses of the decision model; each can be switched on alone
PARTS = (*DECIDES, "sentences")  # everything that can be switched on; "sentences" searches by the sentence and needs no model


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
    if not CUTOFFS.exists():
        return Cutoffs()
    try:
        return Cutoffs(**json.loads(CUTOFFS.read_text()))
    except (ValueError, TypeError) as error:  # a damaged file must not stop a review, and the defaults are safe
        log.warning("%s could not be used (%s); the default cut-offs stand in", CUTOFFS, error)
        return Cutoffs()


def save_cutoffs(found: Cutoffs) -> Path:
    CUTOFFS.parent.mkdir(parents=True, exist_ok=True)
    CUTOFFS.write_text(json.dumps({"likely": found.likely, "related": found.related}))
    return CUTOFFS


def library(store: Store) -> Library:
    """The policy library: only the Purpose, Policy and Procedure sections are searched."""
    return Library(store, Sectioner(keep=POLICY_SECTIONS))


def parts_from(text: str | None) -> tuple[str, ...]:
    """ "second,rank" -> ("second", "rank"). Raises on a name that is not a part."""
    wanted = tuple(part.strip() for part in (text or "").split(",") if part.strip())
    if unknown := [part for part in wanted if part not in PARTS]:
        raise ValueError(f"not a part that can be switched on: {', '.join(unknown)} (choose from {', '.join(PARTS)})")
    return wanted


def assessor(store: Store, pins: Collection[str] = (), parts: Collection[str] = ()) -> Assessor:
    """The assessor with the real models. `parts` switches on extras; none is the plain tool."""
    writing, verifier = writer(), QuoteVerifier(store.document)
    retriever, reviewers = KeywordRetriever(store), []
    if "sentences" in parts:
        retriever = SentenceRetriever(retriever, store)
    if set(parts) & set(DECIDES):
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
