"""Prove that a quote really appears where it is said to. No model involved."""

from __future__ import annotations

import unicodedata
from collections.abc import Callable, Iterable

from readily.domain import Citation, Document

MIN_QUOTE_CHARS = 20  # after whitespace is removed; shorter quotes prove nothing

_SAME = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"', "–": "-", "—": "-", "­": ""})


class QuoteVerifier:
    def __init__(self, document: Callable[[str], Document | None]):
        self._document = document

    def locate(self, claimed: Citation | None) -> Citation | None:
        """The citation as it really appears, or None if the quote is not in the document.

        Models are often one page off, so the neighbouring pages are tried as well.
        """
        document = self._document(claimed.document_id) if claimed else None
        if document is None:
            return None
        for number in (claimed.page, claimed.page - 1, claimed.page + 1):
            text = document.page(number)
            found = find_ignoring_layout(claimed.quote, text) if text else None
            if found:
                return Citation(document.id, number, found)
        return None

    def keep_real(self, claimed: Iterable[Citation]) -> tuple[Citation, ...]:
        return tuple(found for found in map(self.locate, claimed) if found)


def find_ignoring_layout(quote: str, text: str) -> str | None:
    """`quote` as it is written in `text`, or None.

    PDF extraction breaks lines, splits words and changes quote marks, so both sides are
    compared with whitespace removed and characters folded. The result is the page's own wording.
    """
    wanted, _ = _squash(quote)
    if len(wanted) < MIN_QUOTE_CHARS:
        return None
    haystack, offsets = _squash(text)
    start = haystack.find(wanted)
    if start < 0:
        return None
    return text[offsets[start] : offsets[start + len(wanted) - 1] + 1]


def squash(text: str) -> str:
    """Text reduced to what must match: no whitespace, no case, plain punctuation."""
    return _squash(text)[0]


def _squash(text: str) -> tuple[str, list[int]]:
    chars, offsets = [], []
    for index, char in enumerate(text):
        for folded in unicodedata.normalize("NFKC", char).translate(_SAME).casefold():
            if not folded.isspace():
                chars.append(folded)
                offsets.append(index)
    return "".join(chars), offsets


def locate(sentence: str, documents: Iterable[Document]) -> Citation | None:
    """Where a sentence stands, in the first of these documents that has it: the page, and the page's own wording.

    This is how evidence a person offers is held to the same rule as evidence a model offers.
    """
    for document in documents:
        for number, text in enumerate(document.pages, start=1):
            if found := find_ignoring_layout(sentence, text):
                return Citation(document.id, number, found)
    return None
