"""The first look at an upload: is this the kind of document it was dropped as?

Code only, no model. The checks are cheap and the first that fails gives the reason the analyst
is shown. Nothing is saved before the screen says yes. It is a guard, not a classifier: it turns
the wrong file into a sentence, and leaves the fine judgement to her, on the next page.
"""

from __future__ import annotations

from dataclasses import dataclass

from readily.core.ingest import PdfLoader
from readily.core.sources import Extraction, QuestionnaireParser, obliging
from readily.domain import Document
from readily.errors import ReadilyError


class Refused(ReadilyError):
    """The upload is not a form this tool can read. The message is shown to the analyst as it is."""


@dataclass(frozen=True)
class Accepted:
    document: Document
    extraction: Extraction


def readable(loader: PdfLoader, name: str, data: bytes, largest: int) -> Document:
    """The upload as a Document, or `Refused`: too large, not a PDF, will not open, or holds no text."""
    if len(data) > largest:
        raise Refused(f"This file is larger than {largest // 1_000_000} MB.")
    if not data.startswith(b"%PDF-"):
        raise Refused("This is not a PDF.")
    try:
        document = loader.read(name, data)
    except Exception as error:  # the PDF reader raises many kinds; to her they all mean the same
        raise Refused("This PDF is damaged or password-protected.") from error
    if sum(len(page.strip()) for page in document.pages) < 200:
        raise Refused("This PDF has no text to read. It may be a scan.")
    return document


def questions_of(parser: QuestionnaireParser, document: Document, fewest: int) -> Extraction | None:
    """The form's questions, or None when the document does not read as a form."""
    extraction = parser.requirements(document)
    asked = [r for r in extraction.requirements if r.text.rstrip().endswith("?")]
    return extraction if len(asked) >= fewest and len(asked) * 2 >= len(extraction.requirements) else None


class FormScreen:
    def __init__(self, loader: PdfLoader, parser: QuestionnaireParser, largest: int = 25_000_000, fewest: int = 3):
        self.largest = largest  # bytes; a caller need read no more than this plus one
        self._loader = loader
        self._parser = parser
        self._fewest = fewest  # questions; fewer than this is not a form

    def screen(self, name: str, data: bytes) -> Accepted:
        """The document and its questions, or `Refused` with the reason."""
        document = readable(self._loader, name, data, self.largest)
        if document.policy:
            raise Refused(f"This is policy {document.policy.number}. Add it under Policies instead.")
        extraction = questions_of(self._parser, document, self._fewest)
        if extraction is None:
            raise Refused("No questions found. Only Submission Review Forms are read here for now.")
        return Accepted(document, extraction)


class GuideScreen:
    """Is an upload a regulator's Guide or letter? The same first checks as a form, then two of its own."""

    def __init__(self, loader: PdfLoader, parser: QuestionnaireParser, largest: int = 25_000_000, fewest: int = 10):
        self.largest = largest
        self._loader = loader
        self._parser = parser
        self._fewest = fewest  # sentences that oblige someone; fewer than this is not a Guide

    def screen(self, name: str, data: bytes) -> Document:
        """The document, or `Refused` with the reason. Nothing is read into obligations here."""
        document = readable(self._loader, name, data, self.largest)
        if document.policy:
            raise Refused(f"This is policy {document.policy.number}. Add it under Policies instead.")
        if questions_of(self._parser, document, fewest=3):
            raise Refused("This is a Submission Review Form. Start a review with it instead.")
        if sum(len(obliging(page)) for page in document.pages) < self._fewest:
            raise Refused("This does not read as a Guide or a letter: almost nothing in it says must, shall or required.")
        return document
