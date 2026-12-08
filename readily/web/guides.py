"""The Guide pages: the shelf, one Guide with what was read from it, and adding a new one.

A Guide page keeps each passage beside the obligations read from it, and accounts for every
passage. Checking the obligations against the policies is not done here: it is a review, on the
review page, whose rows are the Guide's obligations on the plan.
"""

from __future__ import annotations

import logging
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
from readily.core.guides import Arrival, Ledger, Obligation, Shelf, asked_in
from readily.core.ingest import Sectioner
from readily.core.screen import GuideScreen, Refused
from readily.core.sources import NOT_READ, TABLE, UNVERIFIED, Extraction, SectionResult
from readily.core.verify import find_ignoring_layout
from readily.domain import Citation, Document, Guide, Passage, Requirement, Verdict
from readily.errors import ReadilyError, report, said
from readily.infra.store import Store
from readily.web.activity import Activity, name_of
from readily.web.remembered import Remembered

log = logging.getLogger(__name__)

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
MOST = 500  # obligations listed at once; a standing or a search brings up the others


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
        kept = {"plan": on_plan, "updated": on_plan and self.updated, "new": on_plan and self.new, "measured": on_plan and self.measured, "todo": on_plan and self.todo, "everyone": True}[wanted]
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


@dataclass(frozen=True)
class Plan:
    """Everything the plan must do and where each obligation stands. Worked out once, for every page that counts it."""

    standing: tuple[tuple[Obligation, str], ...]  # each obligation with where it stands: one of STANDS
    decided: int  # how many of them she has decided herself
    numbers: Mapping[str, dict[str, int]]  # for each Guide that has been read: on the plan, checked, to write or update

    def counts(self) -> Counter[str]:
        return Counter(stand for _, stand in self.standing)


class GuideReader(Protocol):
    """What reads a Guide: all of it, or once more the passages that failed. It counts as it goes."""

    total: int
    done: int

    def requirements(self, document: Document) -> Extraction: ...
    def again(self, document: Document, earlier: Extraction) -> Extraction: ...


class Readings:
    """Guides being read into obligations in the background."""

    def __init__(self, store: Store, reader: Callable[[], GuideReader], activity: Activity | None = None):
        self._store = store
        self._reader = reader  # raises RuntimeError when it cannot be built, such as with no key
        self._activity = activity or Activity()  # where a reading says how far it has got, for every page to show
        self._running: dict[str, GuideReader] = {}
        self._stopped: dict[str, str] = {}

    def start(self, document_id: str) -> None:
        """Read the Guide, or, if it has been read, only the passages that could not be read."""
        if document_id in self._running:
            return
        try:
            reader = self._reader()
        except (RuntimeError, ReadilyError) as error:  # no key, or a model that cannot be set up
            self._stopped[document_id] = said(error)
            self._task(document_id).stop(said(error))
            log.warning("guide %s was not read: %s", document_id[:8], error)
            return
        self._stopped.pop(document_id, None)
        self._running[document_id] = reader
        threading.Thread(target=self._work, args=(document_id, reader), daemon=True).start()

    def _task(self, document_id: str, reader: GuideReader | None = None):
        watch = (lambda: (reader.done, reader.total)) if reader else None  # the reader counts its own passages
        return self._activity.start(f"reading:{document_id}", "Reading", "Read", name_of(self._store, document_id), f"/guides/{document_id}", "passages", watch)

    def running(self, document_id: str) -> bool:
        return document_id in self._running

    def under_way(self) -> dict[str, tuple[int, int]]:
        """Every Guide being read now, with (passages finished, passages to read)."""
        return {document_id: (reader.done, reader.total) for document_id, reader in list(self._running.items())}

    def progress(self, document_id: str) -> tuple[int, int]:
        """(passages finished, passages to read) for the reading under way."""
        reader = self._running.get(document_id)
        return (reader.done, reader.total) if reader else (0, 0)

    def stopped(self, document_id: str) -> str | None:
        """Why the last reading did not start, or why nothing was kept from it."""
        return self._stopped.get(document_id)

    def _work(self, document_id: str, reader: GuideReader) -> None:
        task = self._task(document_id, reader)
        try:
            document, earlier = self._store.document(document_id), self._store.extraction(document_id, Extraction)
            extraction = reader.again(document, earlier) if earlier else reader.requirements(document)
            failed = [section for section in extraction.sections if section.unread]
            if failed and len(failed) == len(extraction.sections):  # a reading with nothing read is not a reading
                self._stopped[document_id] = f"Nothing could be read: {failed[0].failure}. Nothing was kept. Press Read to try again once that is fixed."
                task.stop(f"Nothing could be read: {failed[0].failure}")
                log.warning("guide %s: none of %d passages could be read: %s", document_id[:8], len(failed), failed[0].failure)
            else:
                self._store.save_extraction(document_id, extraction)
                task.finish(failed=len(failed))
                log.info("guide %s: read, %d of %d passages could not be read", document_id[:8], len(failed), len(extraction.sections))
        except Exception as error:  # a failed passage is kept inside the reading; this is the whole reading failing
            why = report(log, f"guide {document_id[:8]}: the reading stopped", error)
            self._stopped[document_id] = f"The reading stopped: {why}. Nothing was kept. Press Read to try again."
            task.stop(why)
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


def counted(verdicts: Sequence[Verdict | None]) -> dict[str, int]:
    """The few numbers shown for one Guide, from where each of its obligations on the plan stands."""
    checked = [verdict for verdict in verdicts if verdict is not None]
    return {"plan": len(verdicts), "checked": len(checked), "todo": sum(verdict is not Verdict.MET for verdict in checked)}


def summary(blocks: Sequence[Block]) -> dict[str, int]:
    return counted([entry.row.verdict for block in blocks for entry in block.entries if entry.requirement.actor == "plan"])


def add_guide_routes(
    app: FastAPI,
    pages: Jinja2Templates,
    store: Store,
    data: Path,
    shelf: Shelf,
    readings: Readings,
    row_of: Callable,
    no_key: Callable,
    labels: Mapping[Verdict, str],
    remembered: Remembered,
) -> Callable[[int], dict]:
    """Register the Guide and Obligation pages. Returns the numbers the home page shows."""
    screen = GuideScreen(*_screen_parts())
    names = {verdict.value: name for verdict, name in labels.items()} | {"unchecked": "Not checked"}

    def the_plan() -> Plan:
        """Two queries and one pass over the readings, however many Guides there are; then kept until something is written."""

        def work() -> Plan:
            found, decided = store.found(), store.decided()
            verdict = lambda requirement: decided.get(requirement.id) or found.get(requirement.id)  # noqa: E731
            numbers = {}
            for guide in store.guides():  # replaced editions keep their numbers too
                extraction = store.extraction(guide.document_id, Extraction)
                if extraction:
                    numbers[guide.document_id] = counted([verdict(r) for r in extraction.requirements if r.actor == "plan"])
            obligations = shelf.obligations()
            standing = tuple((obligation, stand_of(verdict(obligation.requirement))) for obligation in obligations)
            return Plan(standing, sum(obligation.requirement.id in decided for obligation in obligations), numbers)

        return remembered("plan", work)

    def read(guide: Guide) -> tuple[Document, list[Block] | None]:
        document = store.document(guide.document_id)
        extraction = store.extraction(guide.document_id, Extraction)
        return document, blocks_of(store, shelf, guide, document, extraction, row_of) if extraction else None

    def totals(few: int) -> dict:
        """What the home page shows: the counts, where the plan stands, and the newest few Guides with how far each has got."""
        plan, current = the_plan(), shelf.current()
        counts = plan.counts()
        checked = len(plan.standing) - counts["unchecked"]
        return {
            "guides": len(current),
            "plan": len(plan.standing),
            "checked": checked,
            "todo": checked - counts["met"],
            "stands": [(key, names[key], counts[key]) for key in STANDS],
            "shelf": [(guide, plan.numbers.get(guide.document_id)) for guide in current[:few]],
        }

    @app.get("/obligations")
    def obligations_page(request: Request, state: str = "all", q: str = ""):
        """Everything the plan must do, from every Guide and letter, in one list, and where it stands."""
        plan, wanted, words = the_plan(), state if state in STANDS else "all", q.lower().split()
        overall = plan.counts()
        matched = [(obligation, stand) for obligation, stand in plan.standing if _says(obligation, words)] if words else plan.standing
        counts = Counter(stand for _, stand in matched)
        kept = [(obligation, stand) for obligation, stand in matched if wanted in ("all", stand)]
        return pages.TemplateResponse(
            request,
            "obligations.html",
            {
                "state": wanted,
                "q": q,
                "line": [(key, names[key], overall[key]) for key in STANDS],
                "chips": [(key, names[key], counts[key]) for key in STANDS],
                "matched": len(matched),
                "total": len(plan.standing),
                "guides": len(shelf.current()),
                "checked": len(plan.standing) - overall["unchecked"],
                "decided": plan.decided,
                "found": len(kept),
                "most": MOST,
                # Only the rows on the page are looked up one by one.
                "shown": [(obligation, row_of(obligation.requirement), STANDS[::-1].index(stand)) for obligation, stand in kept[:MOST]],
            },
        )

    @app.get("/readings")
    def readings_now():
        """Every Guide being read now and how far it has got, for the list to show without reloading."""
        return readings.under_way()

    def guide_or_404(document_id: str) -> Guide:
        guide = store.guide(document_id)
        if guide is None:
            raise HTTPException(404, "no such guide")
        return guide

    @app.get("/guides")
    def guides_page(request: Request, refused: str = "", replaced: bool = False):
        """The shelf. Nothing is opened to draw it: the page counts and the numbers are looked up for all of them at once."""
        everything, current, plan, pages_in = store.guides(), shelf.current(), the_plan(), store.guide_pages()
        newer = {guide.replaces: guide for guide in everything if guide.replaces}
        return pages.TemplateResponse(
            request,
            "guides.html",
            {
                "rows": [(g, pages_in.get(g.document_id, 0), plan.numbers.get(g.document_id), newer.get(g.document_id)) for g in (everything if replaced else current)],
                "refused": refused,
                "replaced": replaced,
                "hidden": len(everything) - len(current),
            },
        )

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
        return pages.TemplateResponse(
            request,
            "guide_arrival.html",
            {
                "document": document,
                "match": match,
                "pages": len(store.document(match.document_id).pages),
            },
        )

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
            "guide": guide,
            "document": document,
            "newer": newer,
            "older": older,
            "filter": filter,
            "q": q,
            "section": section,
            "reading": readings.running(document_id),
            "progress": readings.progress(document_id),
            "stopped": readings.stopped(document_id),
            "no_key": no_key(),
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
        return pages.TemplateResponse(
            request,
            "guide.html",
            {
                **context,
                "read": True,
                "filter": wanted,
                "chips": chips,
                "ledger": ledger,
                "numbers": summary(blocks),
                "piles": [("nothing", PILES["nothing"], len(piles["nothing"])), ("yourself", PILES["yourself"], ledger.yourself)],
                "shown": shown,
                "outline": outline,
                "found": sum(len(entries) for _, entries in shown),
                "unclaimed": extraction.unclaimed if wanted == "yourself" else (),
                "failure": next((section.failure for section in extraction.sections if section.unread), ""),
            },
        )

    return totals


def stand_of(verdict: Verdict | None) -> str:
    """Where one obligation stands: by her decision if she has made one, else by what the tool found, else unchecked."""
    return verdict.value if verdict else "unchecked"


def _says(obligation: Obligation, words: Sequence[str]) -> bool:
    """Whether an obligation, its sentence or its Guide's name has every one of these words."""
    requirement = obligation.requirement
    text = f"{requirement.text} {requirement.source.quote} {obligation.guide.short_name}".lower()
    return all(word in text for word in words)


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
