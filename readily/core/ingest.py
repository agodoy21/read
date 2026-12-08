"""Read a PDF into a Document, and cut a Document into searchable passages."""

from __future__ import annotations

import hashlib
import io
import re
from collections.abc import Collection
from datetime import date, datetime
from pathlib import Path

from pypdf import PdfReader

from readily.domain import Document, Passage, PolicyHeader

_NUMBER = r"[A-Z]{2,4}\.\d+[A-Za-z]*"
_STAMP = r"(?:Revised|Effective)(?: Date)?:\s*([\d/]{8,10})"
# "Page 2 of 18 GG.1503: <title, often wrapped over lines> Revised: 09/01/2024", printed on every page.
_RUNNING_HEADER = re.compile(rf"Page\s+\d+\s+of\s+\d+\s+({_NUMBER}):\s*(.{{1,300}}?)\s+{_STAMP}", re.S)
_PAGE_TOP = re.compile(rf"\s*(?:Page\s+\d+\s+of\s+\d+(?:\s+{_NUMBER}:.{{1,300}}?{_STAMP})?|\d{{1,4}}[ \t]*\n)", re.S)
_HEADING = re.compile(r"^\s*[IVX]{1,5}\.\s+([A-Z][A-Z0-9 ,&/'()\-]{3,}?)\s*$")

# The parts of a policy that commit the plan to something. Only these are searched.
POLICY_SECTIONS = ("PURPOSE", "POLICY", "PROCEDURE")

_SENTENCE_END = re.compile(r"(?<=[.;?!])\s+(?=[A-Z0-9(\"“])")


def sentences(text: str, shortest: int = 30) -> list[str]:
    """A passage as sentences, in the policy's own words with the line breaks tidied. Fragments are dropped."""
    parts = (part.strip() for part in _SENTENCE_END.split(" ".join(text.split())))
    return [part for part in parts if len(part) >= shortest]


class PdfLoader:
    def load(self, path: Path) -> Document:
        """A PDF file as a Document."""
        return self.read(path.name, path.read_bytes())

    def read(self, name: str, data: bytes) -> Document:
        """Hash the bytes, extract page text, and read the policy header if there is one. Touches no disk."""
        pages = tuple(page.extract_text() or "" for page in PdfReader(io.BytesIO(data)).pages)
        return Document(
            id=hashlib.sha256(data).hexdigest(),
            name=name,
            pages=pages,
            policy=read_policy_header(name, pages),
        )


def read_policy_header(name: str, pages: tuple[str, ...]) -> PolicyHeader | None:
    """The policy's number, title, programs and revision date, or None if this is not a policy.

    Most policies print a labelled header on page 1. The rest carry the same facts only in
    the running header of later pages, so that is the fallback.
    """
    first = pages[0] if pages else ""
    running = next((m for m in map(_RUNNING_HEADER.search, pages[:4]) if m), None)
    labelled = re.search(rf"Policy:\s*({_NUMBER})", first)
    number = labelled.group(1) if labelled else running.group(1) if running else None
    if number is None:
        return None

    title = re.search(r"Title:\s*(.+?)\s*Department:", first, re.S)
    stated = re.search(r"Applicable to:(.{0,200}?)(?:I\.\s+PURPOSE|$)", first, re.S)
    return PolicyHeader(
        number=number,
        title=_one_line(title.group(1) if title else running.group(2) if running else name),
        programs=frozenset(re.findall(r"☒\s*([A-Za-z\-]+)", stated.group(1))) if stated else frozenset(),
        revised=_revised(first, running),
    )


def _revised(first_page: str, running: re.Match[str] | None) -> date:
    for label in ("Revised Date", "Effective Date"):
        if found := re.search(rf"{label}:\s*([\d/]{{8,10}})", first_page):
            return _as_date(found.group(1))
    return _as_date(running.group(3)) if running else date.min


def _as_date(text: str) -> date:
    """A header date. One real header reads "11/072024", so only the digits are trusted."""
    digits = re.sub(r"\D", "", text)
    return datetime.strptime(digits, "%m%d%Y").date() if len(digits) == 8 else date.min


def _one_line(text: str) -> str:
    return " ".join(text.split())


class Sectioner:
    """Cuts a document into passages on its Roman-numeral headings.

    A passage never crosses a page, so its page number is always exact.
    """

    def __init__(self, keep: Collection[str] | None = None, max_chars: int = 4000):
        self._keep = keep
        self._max_chars = max_chars

    def passages(self, document: Document) -> list[Passage]:
        section, found = "", []
        for number, page in enumerate(document.pages, start=1):
            lines: list[str] = []
            for line in _body_lines(page):
                heading = _HEADING.match(line)
                if heading:
                    found += self._cut(document.id, number, section, lines)
                    section, lines = _one_line(heading.group(1)), []
                else:
                    lines.append(line)
            found += self._cut(document.id, number, section, lines)
        return found

    def _cut(self, document_id: str, page: int, section: str, lines: list[str]) -> list[Passage]:
        if self._keep is not None and section not in self._keep:
            return []
        pieces, current = [], ""
        for paragraph in re.split(r"\n\s*\n", "\n".join(lines)):
            if current and len(current) + len(paragraph) > self._max_chars:
                pieces.append(current)
                current = ""
            current = f"{current}\n\n{paragraph}" if current else paragraph
        pieces.append(current)
        return [Passage(document_id, page, section, text.strip()) for text in pieces if text.strip()]


def _body_lines(page: str) -> list[str]:
    """The page's lines without the page number and policy line printed at its top."""
    top = _PAGE_TOP.match(page)
    return page[top.end() if top else 0 :].splitlines()
