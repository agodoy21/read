"""A regulator's Guides and letters: what is on file, what a new one is to them, and what a form asks of them.

A Guide is read into obligations by `GuideExtractor` and checked against the policies by the same
`Assessor` a form question uses. This module adds only what a Guide needs of its own:

    Shelf      which Guides are on file, whether a new file is one of them again, and everything they ask of the plan
    Ledger     every passage of a Guide in exactly one pile, so nothing is skipped silently
    source_of  the Guide page a form question cites
    asked_in   the form questions that cite each page of a Guide

Nothing here asks a model.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from functools import lru_cache
from pathlib import Path

from readily.core.ingest import Sectioner
from readily.core.sources import NOT_READ, TABLE, UNVERIFIED, Extraction, mostly_table, obliging
from readily.core.verify import squash
from readily.domain import Citation, Document, Guide, Requirement
from readily.infra.store import Store

_LETTER = re.compile(r"(?:APL|ALL PLAN LETTER)\s*(\d{2})\s*-\s*(\d{3})", re.I)
_UPDATED = re.compile(r"Updated\s+([A-Z][a-z]+(?:\s+\d{1,2},)?\s+\d{4})")
_DATED = re.compile(r"DATE:\s*([A-Z][a-z]+\s+\d{1,2},\s+\d{4})")
_SUBJECT = re.compile(r"SUBJECT:\s*(.{5,160}?)\s*(?:PURPOSE|BACKGROUND|POLICY|$)")
_PAGE = re.compile(r"pages?\s*(\d+)", re.I)
_SUPERSEDES = re.compile(r"supersedes?\b[^.]{0,60}?(?:APL|All Plan Letter)\s*(\d{2})\s*-\s*(\d{3})", re.I)


def header(document: Document) -> tuple[str, str, str]:
    """A Guide's (title, edition, short name), read from its first page.

    A Policy Guide prints its title and "Updated <month year>" there. A letter prints its number,
    a date and a subject. Whatever is missing falls back to something plain: the file's name for
    the title, nothing for the edition.
    """
    first = re.sub(r"^\d{1,3}\s+", "", " ".join((document.pages[0] if document.pages else "").split()))
    letter, updated, subject = _LETTER.search(first), _UPDATED.search(first), _SUBJECT.search(first)
    number = f"APL {letter.group(1)}-{letter.group(2)}" if letter else ""
    if number and subject:
        title = f"{number}: {subject.group(1)}"
    else:
        title = (first[: updated.start()] if updated else first[:120]).strip(" -:·") or Path(document.name).stem
    dated = updated or _DATED.search(first)
    return title, dated.group(1) if dated else "", number or title


@dataclass(frozen=True)
class Obligation:
    """One thing the plan must do, with every Guide and letter that says so.

    It is shown as the first Guide on the shelf read it. Another Guide states the same obligation
    only when an obligation was read there from the same sentence, layout aside: anything looser
    would look like proof that two documents agree.
    """

    guide: Guide  # where it was read
    requirement: Requirement  # its wording, its sentence and its page there
    updated: bool  # that Guide marks its section "(Updated …)"
    also: tuple[Guide, ...] = ()  # other Guides and letters whose reading has the same sentence


class Arrival(StrEnum):
    NEW = "new"  # like nothing on file
    HELD = "held"  # the same bytes are already here
    LOOKS_LIKE = "looks_like"  # the same title, or mostly the same sentences: ask her whether it replaces that one


class Shelf:
    """The Guides on file, and what a new one is to them. The only place that decides "similar"."""

    def __init__(self, store: Store, alike: float = 0.6):
        self._store = store
        self._alike = alike  # the share of a new file's obliging sentences that must already be on file

    def arrival(self, document: Document) -> tuple[Arrival, Guide | None]:
        """What an uploaded file is to the shelf, and the Guide it matches if there is one."""
        if held := self._store.guide(document.id):
            return Arrival.HELD, held
        title, sentences = squash(header(document)[0]), _obliging(document)
        superseded = {f"APL {year}-{number}" for year, number in _SUPERSEDES.findall(" ".join(document.pages[:1]))}
        closest, share = None, 0.0
        for guide in self.current():
            if squash(guide.title) == title or guide.short_name in superseded:  # a letter may say what it supersedes
                return Arrival.LOOKS_LIKE, guide
            shared = len(sentences & _obliging(self._store.document(guide.document_id))) / len(sentences) if sentences else 0.0
            if shared > share:
                closest, share = guide, shared
        return (Arrival.LOOKS_LIKE, closest) if share >= self._alike else (Arrival.NEW, None)

    def add(self, document: Document, replaces: Guide | None = None, today: date | None = None) -> Guide:
        """Put a Guide on file. Its obligations are read later, when she asks."""
        title, edition, short_name = header(document)
        added = f"added {(today or date.today()):%d %b %Y}"
        guide = Guide(document.id, title, edition or added, short_name, replaces.document_id if replaces else None)
        self._store.save_document(document)
        self._store.save_guide(guide)
        return guide

    def current(self) -> list[Guide]:
        """Every Guide that no other Guide replaces, newest first."""
        guides = self._store.guides()
        replaced = {guide.replaces for guide in guides}
        return [guide for guide in guides if guide.document_id not in replaced]

    def obligations(self) -> list[Obligation]:
        """Everything the plan must do, from every current Guide that has been read, each sentence once.

        A sentence two Guides were both read from gives its obligations once, from the first of them
        on the shelf; the other is named beside each. Obligations on DHCS, providers and others are left out.
        One pass over the readings, so a hundred Guides cost a hundred readings and no more.
        """
        read = []  # (guide, its section is marked updated, the obligation, its sentence with layout removed)
        for guide in self.current():
            extraction = self._store.extraction(guide.document_id, Extraction)
            for section in extraction.sections if extraction else ():
                read += [(guide, section.updated, r, _sentence(r.source.quote)) for r in section.requirements if r.actor == "plan"]
        stated: dict[str, list[Guide]] = {}  # each sentence -> the Guides that state it, in shelf order
        for guide, _, _, sentence in read:
            if guide not in stated.setdefault(sentence, []):
                stated[sentence].append(guide)
        return [Obligation(guide, r, updated, tuple(stated[sentence][1:])) for guide, updated, r, sentence in read if stated[sentence][0] is guide]

    def replaced_by(self, guide: Guide) -> Guide | None:
        return next((other for other in self._store.guides() if other.replaces == guide.document_id), None)

    def new_since(self, guide: Guide, extraction: Extraction) -> frozenset[str]:
        """Ids of the obligations whose sentence is not, word for word, in the edition this Guide replaced.

        Empty when nothing was replaced. A changed sentence counts as new, so a change is never hidden.
        """
        old = self._store.document(guide.replaces) if guide.replaces else None
        if old is None:
            return frozenset()
        before = squash("\n".join(old.pages))
        return frozenset(r.id for r in extraction.requirements if squash(r.source.quote) not in before)

    def earlier(self, guide: Guide, requirement: Requirement) -> Requirement | None:
        """The same obligation in the edition this Guide replaced: the one read from the same sentence."""
        old = self._store.extraction(guide.replaces, Extraction) if guide.replaces else None
        wanted = squash(requirement.source.quote)
        return next((r for r in old.requirements if squash(r.source.quote) == wanted), None) if old else None


@lru_cache(maxsize=200_000)
def _sentence(quote: str) -> str:
    """A quote with its layout removed. Kept, because the same sentences are compared on every visit."""
    return squash(quote)


def _obliging(document: Document | None) -> frozenset[str]:
    return frozenset(squash(sentence) for page in (document.pages if document else ()) for sentence in obliging(page))


@dataclass(frozen=True)
class Ledger:
    """Every passage of a Guide, in exactly one pile. The four piles sum to `passages`."""

    passages: int
    with_obligations: int
    with_none: int  # the reader said why
    tables: int  # mostly a table: read these yourself
    not_read: int  # the reader failed, or its quotes were not on the page: read these yourself
    obliging: int  # sentences that say must, shall, required to or may not
    unclaimed: int  # of those, the ones inside no obligation: read these yourself

    @classmethod
    def of(cls, document: Document, extraction: Extraction) -> Ledger:
        reasons = [section.none_because or "" for section in extraction.sections if not section.requirements]
        tables = sum(reason == TABLE for reason in reasons)
        not_read = sum(reason == UNVERIFIED or reason.startswith(NOT_READ) for reason in reasons)
        prose = [passage.text for passage in Sectioner().passages(document) if not mostly_table(passage.text)]
        return cls(
            passages=len(extraction.sections),
            with_obligations=len(extraction.sections) - len(reasons),
            with_none=len(reasons) - tables - not_read,
            tables=tables,
            not_read=not_read,
            obliging=sum(len(obliging(text)) for text in prose),
            unclaimed=len(extraction.unclaimed),
        )

    @property
    def yourself(self) -> int:
        """How many things the tool could not vouch for."""
        return self.tables + self.not_read + self.unclaimed


def source_of(requirement: Requirement, guides: Sequence[Guide]) -> Citation | None:
    """The Guide page a form question cites, if that Guide is on file.

    A question carries its reference, such as "APL 25-008, page 2". A Guide answers to its short
    name and to its title. Spaces, case and punctuation marks are ignored; the page number does the rest.
    """
    wanted, page = squash(requirement.reference), _PAGE.search(requirement.reference)
    for guide in guides:
        if any(name and name in wanted for name in (squash(guide.short_name), squash(guide.title))):
            return Citation(guide.document_id, int(page.group(1)) if page else 1, "")
    return None


def asked_in(guide: Guide, forms: Sequence[tuple[Document, Extraction]]) -> dict[int, list[tuple[Document, Requirement]]]:
    """For each page of a Guide, the form questions that cite it."""
    pages: dict[int, list[tuple[Document, Requirement]]] = {}
    for form, extraction in forms:
        for question in extraction.requirements:
            cited = source_of(question, [guide])
            if cited:
                pages.setdefault(cited.page, []).append((form, question))
    return pages
