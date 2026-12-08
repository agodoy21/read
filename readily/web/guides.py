"""The Guide pages: the shelf, one Guide with what was read from it, and adding a new one.

A Guide page keeps each passage beside the obligations read from it, and accounts for every
passage. Checking the obligations against the policies is not done here: it is a review, on the
review page, whose rows are the Guide's obligations on the plan.
"""

from __future__ import annotations

import threading
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol
from urllib.parse import quote as url_quote

from fastapi import FastAPI, Form, HTTPException, Request, UploadFile
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates

from readily.core.decide import MEASURE
from readily.core.guides import Arrival, Ledger, Shelf, asked_in
from readily.core.ingest import Sectioner
from readily.core.screen import GuideScreen, Refused
from readily.core.sources import NOT_READ, TABLE, UNVERIFIED, Extraction, SectionResult
from readily.core.verify import find_ignoring_layout
from readily.domain import Citation, Document, Guide, Passage, Requirement, Verdict
from readily.infra.store import Store

# How the obligations can be narrowed. Every one but "everyone" means "on the plan, and …".
FILTERS = {
    "plan": "On the plan",
    "updated": "Updated this edition",
    "new": "New since last edition",
    "measured": "With a number or deadline",
    "todo": "To write or update",
    "everyone": "Everyone",
}
PILES = {"nothing": "Passages with nothing", "yourself": "Read these yourself"}
# Where an obligation stands against the policies, most pressing first. The last is one nobody has checked.
STANDS = ("conflict", "not_found", "partial", "met", "unchecked")


@dataclass(frozen=True)
class Entry:
    """One obligation as the Guide page shows it."""

    requirement: Requirement
    updated: bool  # its section is marked "(Updated …)" by the Guide itself
    new: bool  # its sentence is not in the edition this Guide replaced
    row: object  # the review row for it: what the policies say, and what she decided
    asked: tuple[tuple[Document, Requirement], ...]  # form questions that cite its page

    @property
    def measured(self) -> bool:
        return bool(MEASURE.search(self.requirement.text))

    @property
    def todo(self) -> bool:
        """Checked, and not fully evidenced: something to write or update."""
        return self.row.verdict is not None and self.row.verdict is not Verdict.MET

    def matches(self, wanted: str, words: Sequence[str]) -> bool:
        on_plan = self.requirement.actor == "plan"
        kept = {"plan": on_plan, "updated": on_plan and self.updated, "new": on_plan and self.new,
                "measured": on_plan and self.measured, "todo": on_plan and self.todo, "everyone": True}[wanted]
        text = f"{self.requirement.text} {self.requirement.source.quote}".lower()
        return kept and all(word in text for word in words)


@dataclass(frozen=True)
class Block:
    """One passage of a Guide, and what was read from it."""

    section: SectionResult
    entries: tuple[Entry, ...]  # every obligation read from it
    parts: tuple[tuple[str, bool], ...]  # the paragraph as (text, was it quoted), in order

    @property
    def pile(self) -> str:
        reason = self.section.none_because or ""
        if self.section.requirements:
            return "obligations"
        return "yourself" if reason in (TABLE, UNVERIFIED) or reason.startswith(NOT_READ) else "nothing"


def marked(text: str, quotes: Sequence[str]) -> tuple[tuple[str, bool], ...]:
    """A paragraph cut into (text, quoted) pieces, so each quoted sentence can be shown marked."""
    spans = []
    for quote in quotes:
        found = find_ignoring_layout(quote, text)
        if found:
            spans.append((text.find(found), text.find(found) + len(found)))
    parts, at = [], 0
    for start, end in sorted(spans):
        if start < at:
            continue  # two quotes overlap: the first is enough
        parts += [(text[at:start], False), (text[start:end], True)]
        at = end
    return tuple(part for part in [*parts, (text[at:], False)] if part[0])


class GuideReader(Protocol):
    """What reads a Guide: all of it, or once more the passages that failed. It counts as it goes."""

    total: int
    done: int

    def requirements(self, document: Document) -> Extraction: ...
    def again(self, document: Document, earlier: Extraction) -> Extraction: ...


class Readings:
    """Guides being read into obligations in the background."""

    def __init__(self, store: Store, reader: Callable[[], GuideReader]):
        self._store = store
        self._reader = reader  # raises RuntimeError when it cannot be built, such as with no key
        self._running: dict[str, GuideReader] = {}
        self._stopped: dict[str, str] = {}

    def start(self, document_id: str) -> None:
        """Read the Guide, or, if it has been read, only the passages that could not be read."""
        if document_id in self._running:
            return
        try:
            reader = self._reader()
        except RuntimeError as error:
            self._stopped[document_id] = str(error)
            return
        self._stopped.pop(document_id, None)
        self._running[document_id] = reader
        threading.Thread(target=self._work, args=(document_id, reader), daemon=True).start()

    def running(self, document_id: str) -> bool:
        return document_id in self._running

    def progress(self, document_id: str) -> tuple[int, int]:
        """(passages finished, passages to read) for the reading under way."""
        reader = self._running.get(document_id)
        return (reader.done, reader.total) if reader else (0, 0)

    def stopped(self, document_id: str) -> str | None:
        """Why the last reading did not start, or why nothing was kept from it."""
        return self._stopped.get(document_id)

    def _work(self, document_id: str, reader: GuideReader) -> None:
        try:
            document, earlier = self._store.document(document_id), self._store.extraction(document_id, Extraction)
            extraction = reader.again(document, earlier) if earlier else reader.requirements(document)
            failed = [section for section in extraction.sections if section.unread]
            if failed and len(failed) == len(extraction.sections):  # a reading with nothing read is not a reading
                self._stopped[document_id] = f"Nothing could be read: {failed[0].failure}. Nothing was kept. Press Read to try again once that is fixed."
            else:
                self._store.save_extraction(document_id, extraction)
        except Exception as error:  # a failed passage is kept inside the reading; this is the whole reading failing
            self._stopped[document_id] = f"The reading stopped: {error}. Nothing was kept. Press Read to try again."
        finally:
            self._running.pop(document_id, None)


def blocks_of(store: Store, shelf: Shelf, guide: Guide, document: Document, extraction: Extraction, row_of: Callable) -> list[Block]:
    """Every passage of a read Guide with its obligations, in reading order."""
    passages: Sequence[Passage | None] = Sectioner().passages(document)
    if len(passages) != len(extraction.sections):  # read with other settings: the paragraphs cannot be lined up
        passages = [None] * len(extraction.sections)
    new = shelf.new_since(guide, extraction)
    forms = [(form, store.extraction(form.id, Extraction)) for form in store.reviews()]
    asked = asked_in(guide, forms)
    return [
        Block(
            section,
            tuple(Entry(r, section.updated, r.id in new, row_of(r), tuple(asked.get(r.source.page, ()))) for r in section.requirements),
            marked(passage.text, [r.source.quote for r in section.requirements]) if passage else (),
        )
        for section, passage in zip(extraction.sections, passages, strict=True)
    ]


def scopes_of(shelf: Shelf, guide: Guide, extraction: Extraction, waiting: set[str]) -> list[tuple[str, str, frozenset[str]]]:
    """How much of a Guide to check: (key, what it is, the ids of its rows not yet assessed). Empty parts are left out."""
    plan = [(section, r) for section in extraction.sections for r in section.requirements if r.actor == "plan" and r.id in waiting]
    new = shelf.new_since(guide, extraction)
    parts = [
        ("updated", "in sections the Guide marks as updated", frozenset(r.id for section, r in plan if section.updated)),
        ("new", "new since the last edition", frozenset(r.id for _, r in plan if r.id in new)),
        ("measured", "with a number or deadline", frozenset(r.id for _, r in plan if MEASURE.search(r.text))),
        ("all", "everything on the plan", frozenset(r.id for _, r in plan)),
    ]
    return [part for part in parts if part[2]]


def summary(blocks: Sequence[Block]) -> dict[str, int]:
    """The few numbers the shelf and the home page show for one Guide."""
    plan = [entry for block in blocks for entry in block.entries if entry.requirement.actor == "plan"]
    return {"plan": len(plan), "checked": sum(e.row.verdict is not None for e in plan), "todo": sum(e.todo for e in plan)}


def add_guide_routes(
    app: FastAPI, pages: Jinja2Templates, store: Store, data: Path, shelf: Shelf, readings: Readings, row_of: Callable, no_key: Callable,
    labels: Mapping[Verdict, str],
) -> Callable[[], dict]:
    """Register the Guide and Obligation pages. Returns the numbers the home page shows."""
    screen = GuideScreen(*_screen_parts())
    names = {verdict.value: name for verdict, name in labels.items()} | {"unchecked": "Not checked"}

    def standing() -> tuple[list[tuple], list[tuple[str, str, int]]]:
        """Every obligation with its review row, and how many stand where: (key, name, count), most pressing first."""
        entries = [(obligation, row_of(obligation.requirement)) for obligation in shelf.obligations()]
        counts = Counter(stand_of(row) for _, row in entries)
        return entries, [(key, names[key], counts[key]) for key in STANDS]

    def read(guide: Guide) -> tuple[Document, list[Block] | None]:
        document = store.document(guide.document_id)
        extraction = store.extraction(guide.document_id, Extraction)
        return document, blocks_of(store, shelf, guide, document, extraction, row_of) if extraction else None

    def totals() -> dict:
        entries, stands = standing()
        checked = sum(row.verdict is not None for _, row in entries)
        todo = sum(row.verdict is not None and row.verdict is not Verdict.MET for _, row in entries)
        return {"guides": len(shelf.current()), "plan": len(entries), "checked": checked, "todo": todo, "stands": stands}

    @app.get("/obligations")
    def obligations_page(request: Request, state: str = "all"):
        """Everything the plan must do, from every Guide and letter, in one list, and where it stands."""
        entries, stands = standing()
        wanted = state if state in STANDS else "all"
        return pages.TemplateResponse(request, "obligations.html", {
            "state": wanted, "stands": stands, "total": len(entries), "guides": len(shelf.current()),
            "checked": sum(row.verdict is not None for _, row in entries), "decided": sum(row.decided for _, row in entries),
            "shown": [(obligation, row, STANDS[::-1].index(stand_of(row))) for obligation, row in entries if wanted in ("all", stand_of(row))],
        })

    def guide_or_404(document_id: str) -> Guide:
        guide = store.guide(document_id)
        if guide is None:
            raise HTTPException(404, "no such guide")
        return guide

    @app.get("/guides")
    def guides_page(request: Request, refused: str = "", replaced: bool = False):
        shown = store.guides() if replaced else shelf.current()
        rows = []
        for guide in shown:
            document, blocks = read(guide)
            rows.append((guide, document, summary(blocks) if blocks is not None else None, shelf.replaced_by(guide)))
        return pages.TemplateResponse(request, "guides.html", {
            "rows": rows, "refused": refused, "replaced": replaced, "hidden": len(store.guides()) - len(shelf.current()),
        })

    @app.post("/guides")
    def add_guide(file: UploadFile):
        """Screen the upload, then say what it is to the shelf. Nothing is read into obligations yet."""
        name, body = Path(file.filename or "upload.pdf").name, file.file.read(screen.largest + 1)
        try:
            document = screen.screen(name, body)
        except Refused as refusal:
            return RedirectResponse(f"/guides?refused={url_quote(f'{name}: {refusal}')}", 303)
        arrival, match = shelf.arrival(document)
        if arrival is Arrival.HELD:
            return RedirectResponse(f"/guides/{document.id}", 303)
        (data / "guides").mkdir(parents=True, exist_ok=True)
        (data / "guides" / name).write_bytes(body)
        if arrival is Arrival.LOOKS_LIKE:
            store.save_document(document)  # held, but not on the shelf until she answers
            return RedirectResponse(f"/guides/{document.id}/arrival?like={match.document_id}", 303)
        shelf.add(document)
        return RedirectResponse(f"/guides/{document.id}", 303)

    @app.get("/guides/{document_id}/arrival")
    def arrival_page(request: Request, document_id: str, like: str):
        document, match = store.document(document_id), store.guide(like)
        if document is None or match is None:
            raise HTTPException(404, "no such upload")
        return pages.TemplateResponse(request, "guide_arrival.html", {
            "document": document, "match": match, "pages": len(store.document(match.document_id).pages),
        })

    @app.post("/guides/{document_id}/arrival")
    def answer_arrival(document_id: str, like: str = Form(), answer: str = Form()):
        document, match = store.document(document_id), store.guide(like)
        if document is None or match is None:
            raise HTTPException(404, "no such upload")
        shelf.add(document, replaces=match if answer == "replace" else None)
        return RedirectResponse(f"/guides/{document_id}", 303)

    @app.post("/guides/{document_id}/read")
    def read_guide(document_id: str):
        guide_or_404(document_id)
        readings.start(document_id)
        return RedirectResponse(f"/guides/{document_id}", 303)

    @app.get("/guides/{document_id}/reading")
    def reading_state(document_id: str):
        """How far the reading has got, for the page to show without reloading."""
        guide_or_404(document_id)
        done, total = readings.progress(document_id)
        return {"running": readings.running(document_id), "done": done, "total": total}

    @app.get("/guides/{document_id}")
    def guide_page(request: Request, document_id: str, filter: str = "plan", q: str = "", section: str = ""):
        guide = guide_or_404(document_id)
        document, blocks = read(guide)
        newer, older = shelf.replaced_by(guide), store.guide(guide.replaces) if guide.replaces else None
        context = {
            "guide": guide, "document": document, "newer": newer, "older": older, "filter": filter, "q": q, "section": section,
            "reading": readings.running(document_id), "progress": readings.progress(document_id),
            "stopped": readings.stopped(document_id), "no_key": no_key(),
        }
        if blocks is None:
            return pages.TemplateResponse(request, "guide.html", {**context, "read": False, "passages": len(Sectioner().passages(document))})

        words = q.lower().split()
        wanted = filter if filter in FILTERS or filter in PILES else "plan"
        everything = [entry for block in blocks for entry in block.entries]
        chips = [(key, name, sum(e.matches(key, ()) for e in everything)) for key, name in FILTERS.items() if key != "new" or guide.replaces]
        piles = {key: [b for b in blocks if b.pile == key] for key in PILES}
        extraction = store.extraction(document_id, Extraction)
        ledger = Ledger.of(document, extraction)
        if wanted in PILES:
            shown, outline = [(block, block.entries) for block in piles[wanted]], []
        else:
            kept = [(block, tuple(e for e in block.entries if e.matches(wanted, words))) for block in blocks]
            kept = [(block, entries) for block, entries in kept if entries]
            outline = _outline(kept)
            shown = [(block, entries) for block, entries in kept if not section or block.section.heading == section]
        return pages.TemplateResponse(request, "guide.html", {
            **context, "read": True, "filter": wanted, "chips": chips, "ledger": ledger, "numbers": summary(blocks),
            "piles": [("nothing", PILES["nothing"], len(piles["nothing"])), ("yourself", PILES["yourself"], ledger.yourself)],
            "shown": shown, "outline": outline, "found": sum(len(entries) for _, entries in shown),
            "unclaimed": extraction.unclaimed if wanted == "yourself" else (),
            "failure": next((section.failure for section in extraction.sections if section.unread), ""),
        })

    return totals


def stand_of(row) -> str:
    """Where one obligation stands: her decision if she has made one, else what the tool found, else unchecked."""
    return row.verdict.value if row.verdict else "unchecked"


def _outline(kept: Sequence[tuple[Block, tuple[Entry, ...]]]) -> list[tuple[str, int, bool]]:
    """Each section that has something to show: (heading, how many obligations, marked updated)."""
    sections: dict[str, list] = {}
    for block, entries in kept:
        entry = sections.setdefault(block.section.heading, [0, False])
        entry[0] += len(entries)
        entry[1] = entry[1] or block.section.updated
    return [(heading, count, updated) for heading, (count, updated) in sections.items()]


def _screen_parts():
    from readily.core.ingest import PdfLoader
    from readily.core.sources import QuestionnaireParser

    return PdfLoader(), QuestionnaireParser()


def page_of(citation: Citation) -> str:
    """The address of a page with a sentence marked on it."""
    return f"/documents/{citation.document_id}/pages/{citation.page}?quote={url_quote(citation.quote)}"
