"""Turn a source document into requirements. One class per kind of document."""

from __future__ import annotations

import hashlib
import logging
import re
import threading
from collections import Counter
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Protocol

from readily import prompts
from readily.core.ingest import PdfLoader, Sectioner
from readily.core.model import LanguageModel, ModelError
from readily.core.verify import QuoteVerifier, squash
from readily.domain import Citation, Document, Passage, Requirement
from readily.errors import ReadilyError, report

log = logging.getLogger(__name__)

_OBLIGING = re.compile(r"\b(must|shall|required to|may not)\b", re.I)
_SENTENCE_END = re.compile(r"(?<=[.;!?])\s+(?=[A-Z(])")
_REFERENCE = re.compile(r"\(Reference:\s*([^)]*)\)")
_ANSWER_BOXES = re.compile(r"No\s+Citation\s*:?")  # the Yes / No / Citation line under each question
_PAGE_FURNITURE = re.compile(r"Rev\. \d\d/\d{4}|Review Findings:")
TABLE = "table: read this page yourself"
UNVERIFIED = "the quotes offered could not be found on the page: read this passage yourself"
NOT_READ = "not read, so read this passage yourself"


@dataclass(frozen=True)
class SectionResult:
    heading: str
    page: int
    updated: bool  # the passage is marked "(Updated ...)"
    requirements: tuple[Requirement, ...]
    none_because: str | None  # set exactly when requirements is empty

    @property
    def unread(self) -> bool:
        """The reader failed on this passage. It says nothing about what the passage holds."""
        return not self.requirements and (self.none_because or "").startswith(NOT_READ)

    @property
    def failure(self) -> str:
        """Why it could not be read, in the model client's words."""
        return (self.none_because or "").removeprefix(NOT_READ).strip(" ()") if self.unread else ""


@dataclass(frozen=True)
class Extraction:
    sections: tuple[SectionResult, ...]
    unclaimed: tuple[Citation, ...] = ()  # obliging sentences no requirement covers

    @property
    def requirements(self) -> list[Requirement]:
        return [r for section in self.sections for r in section.requirements]


class RequirementSource(Protocol):
    def requirements(self, document: Document) -> Extraction: ...


class ExtractionError(ReadilyError):
    """The model returned neither obligations nor a reason for having none."""


# A regulator's guide: a model reads each passage.


@dataclass(frozen=True)
class DraftObligation:
    text: str
    actor: str
    quote: str


@dataclass(frozen=True)
class DraftSection:
    obligations: tuple[DraftObligation, ...] = ()
    none_because: str | None = None


class GuideExtractor:
    def __init__(self, model: LanguageModel, sectioner: Sectioner, verifier: QuoteVerifier, workers: int = 1):
        self._model = model
        self._sectioner = sectioner
        self._verifier = verifier
        self._workers = workers
        self.total = self.done = 0  # passages in the reading under way, and how many are finished
        self._counting = threading.Lock()

    def requirements(self, document: Document) -> Extraction:
        """Read every passage."""
        return self._reading(document, earlier=None)

    def again(self, document: Document, earlier: Extraction) -> Extraction:
        """Read once more only the passages that could not be read, and keep the rest as they are."""
        return self._reading(document, earlier)

    def _reading(self, document: Document, earlier: Extraction | None) -> Extraction:
        passages = self._sectioner.passages(document)
        kept = list(earlier.sections) if earlier and len(earlier.sections) == len(passages) else [None] * len(passages)
        wanted = [index for index, section in enumerate(kept) if section is None or section.unread]
        self.total, self.done = len(wanted), 0
        with ThreadPoolExecutor(self._workers) as pool:  # passages are independent; order is kept
            for index, section in zip(wanted, pool.map(self._read_or_report, (passages[index] for index in wanted)), strict=True):
                kept[index] = section
        sections = _placed(kept)
        return Extraction(sections, unclaimed=obliging_sentences_outside(sections, passages))

    def _read_or_report(self, passage: Passage) -> SectionResult:
        """One failed passage must not lose the rest, and must never pass as "nothing here"."""
        try:
            return self._read(passage)
        except (ModelError, ExtractionError) as error:
            report(log, f"page {passage.page} could not be read", error)
            return SectionResult(passage.section, passage.page, "(Updated" in passage.text, (), f"{NOT_READ} ({error})")
        finally:
            with self._counting:
                self.done += 1

    def _read(self, passage: Passage) -> SectionResult:
        def result(requirements: Iterable[Requirement], none_because: str | None) -> SectionResult:
            return SectionResult(passage.section, passage.page, "(Updated" in passage.text, tuple(requirements), none_because)

        if mostly_table(passage.text):
            return result((), TABLE)
        draft = self._model.ask(prompts.extract(passage), DraftSection)
        if not draft.obligations:
            if not draft.none_because:
                raise ExtractionError(f"page {passage.page}: no obligations and no reason given")
            return result((), draft.none_because)

        proven = [
            _requirement(passage.document_id, obligation.text, obligation.actor, source)
            for obligation in draft.obligations
            if (source := self._verifier.locate(Citation(passage.document_id, passage.page, obligation.quote)))
        ]
        return result(proven, None if proven else UNVERIFIED)


def _placed(sections: Iterable[SectionResult]) -> tuple[SectionResult, ...]:
    """Name each obligation by where it sits: "p47·2" is the second one read from page 47."""
    seen: Counter[int] = Counter()
    placed = []
    for section in sections:
        named = []
        for requirement in section.requirements:
            seen[requirement.source.page] += 1
            named.append(replace(requirement, label=f"p{requirement.source.page}·{seen[requirement.source.page]}"))
        placed.append(replace(section, requirements=tuple(named)))
    return tuple(placed)


def obliging(text: str) -> list[str]:
    """The sentences of a text that say must, shall, required to or may not."""
    return [sentence for sentence in _SENTENCE_END.split(" ".join(text.split())) if _OBLIGING.search(sentence)]


def obliging_sentences_outside(sections: Iterable[SectionResult], passages: Iterable[Passage]) -> tuple[Citation, ...]:
    """Every "must / shall / required" sentence that no extracted requirement quotes.

    Uses no model, so it cannot share a model's blind spots.
    """
    quoted = [squash(r.source.quote) for section in sections for r in section.requirements]
    missed = []
    for passage in passages:
        if mostly_table(passage.text):
            continue
        for sentence in obliging(passage.text):
            if not _overlaps(squash(sentence), quoted):
                missed.append(Citation(passage.document_id, passage.page, sentence))
    return tuple(missed)


def _overlaps(sentence: str, quotes: list[str]) -> bool:
    return any(sentence in quote or quote in sentence for quote in quotes)


def mostly_table(text: str) -> bool:
    words = text.split()
    return len(words) >= 40 and sum(len(word) <= 2 for word in words) > len(words) / 2


# A Submission Review Form: parsed in code.


class QuestionnaireParser:
    """One requirement per question.

    Every question ends with a "(Reference: ...)" line. That line survives text extraction
    intact, which the question numbers do not, so it is what the form is split on.
    """

    def requirements(self, document: Document) -> Extraction:
        text, page_starts = _joined(document.pages)
        cursor = max(text.find("Review Findings:"), 0)
        sections = []
        for count, reference in enumerate(_REFERENCE.finditer(text), start=1):
            block = text[cursor : reference.start()]
            body = _ANSWER_BOXES.split(_PAGE_FURNITURE.sub(" ", block))[-1]
            numbered = re.match(r"\s*(\d{1,3})\s*\.\s*", body)
            question = " ".join(body[numbered.end() if numbered else 0 :].split())
            page = _page_of(reference.start() - len(body.lstrip()), page_starts)
            requirement = _requirement(
                document.id,
                question,
                actor="plan",
                source=Citation(document.id, page, question),
                label=f"Q{numbered.group(1) if numbered else count}",
                reference=" ".join(reference.group(1).split()),
            )
            sections.append(SectionResult(requirement.label, page, False, (requirement,), None))
            cursor = reference.end()
        return Extraction(tuple(sections))


def _joined(pages: tuple[str, ...]) -> tuple[str, list[int]]:
    starts, total = [], 0
    for page in pages:
        starts.append(total)
        total += len(page) + 1
    return "\n".join(pages), starts


def _page_of(offset: int, page_starts: list[int]) -> int:
    return sum(1 for start in page_starts if start <= offset) or 1


def _requirement(document_id: str, text: str, actor: str, source: Citation, **extra: str) -> Requirement:
    digest = hashlib.sha256(f"{document_id}:{squash(text)}".encode()).hexdigest()[:16]
    return Requirement(digest, text, actor, source, **extra)


def form_questions(path: Path) -> list[Requirement]:
    """The questions of a Submission Review Form, read from its PDF."""
    return QuestionnaireParser().requirements(PdfLoader().load(path)).requirements
