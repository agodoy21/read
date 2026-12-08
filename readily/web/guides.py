"""The Guide pages: the shelf, one Guide with what was read from it, and adding a new one.

A Guide page keeps each passage beside the obligations read from it, and accounts for every
passage. Checking the obligations against the policies is not done here: it is a review, on the
review page, whose rows are the Guide's obligations on the plan.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote as url_quote

from fastapi import APIRouter, Form, HTTPException, Request, UploadFile
from fastapi.responses import RedirectResponse

from readily.core.answers import LABELS
from readily.core.decide import MEASURE
from readily.core.guides import Arrival, Ledger, Obligation, Shelf, asked_in
from readily.core.ingest import PdfLoader, Sectioner
from readily.core.screen import GuideScreen, Refused
from readily.core.sources import NOT_READ, TABLE, UNVERIFIED, Extraction, QuestionnaireParser, SectionResult
from readily.core.verify import find_ignoring_layout
from readily.domain import Document, Guide, Passage, Requirement, Verdict
from readily.infra.store import Store
from readily.web.services import At, Services

router = APIRouter()
SCREEN = GuideScreen(PdfLoader(), QuestionnaireParser())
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


NAMES = {verdict.value: name for verdict, name in LABELS.items()} | {"unchecked": "Not checked"}


def the_plan(at: Services) -> Plan:
    """Two queries and one pass over the readings, however many Guides there are; then kept until something is written."""
    store = at.store

    def work() -> Plan:
        found, decided = store.found(), store.decided()
        verdict = lambda requirement: decided.get(requirement.id) or found.get(requirement.id)  # noqa: E731
        numbers = {}
        for guide in store.guides():  # replaced editions keep their numbers too
            extraction = store.extraction(guide.document_id, Extraction)
            if extraction:
                numbers[guide.document_id] = counted([verdict(r) for r in extraction.requirements if r.actor == "plan"])
        obligations = at.shelf.obligations()
        standing = tuple((obligation, stand_of(verdict(obligation.requirement))) for obligation in obligations)
        return Plan(standing, sum(obligation.requirement.id in decided for obligation in obligations), numbers)

    return at.remembered("plan", work)


def totals(at: Services, few: int) -> dict:
    """What the home page shows: the counts, where the plan stands, and the newest few Guides with how far each has got."""
    plan, current = the_plan(at), at.shelf.current()
    counts = plan.counts()
    checked = len(plan.standing) - counts["unchecked"]
    return {
        "guides": len(current),
        "plan": len(plan.standing),
        "checked": checked,
        "todo": checked - counts["met"],
        "stands": [(key, NAMES[key], counts[key]) for key in STANDS],
        "shelf": [(guide, plan.numbers.get(guide.document_id)) for guide in current[:few]],
    }


def guide_or_404(at: Services, document_id: str) -> Guide:
    guide = at.store.guide(document_id)
    if guide is None:
        raise HTTPException(404, "no such guide")
    return guide


@router.get("/obligations")
def obligations_page(request: Request, at: At, state: str = "all", q: str = ""):
    """Everything the plan must do, from every Guide and letter, in one list, and where it stands."""
    plan, wanted, words = the_plan(at), state if state in STANDS else "all", q.lower().split()
    overall = plan.counts()
    matched = [(obligation, stand) for obligation, stand in plan.standing if _says(obligation, words)] if words else plan.standing
    counts = Counter(stand for _, stand in matched)
    kept = [(obligation, stand) for obligation, stand in matched if wanted in ("all", stand)]
    return at.render(
        request,
        "obligations.html",
        {
            "state": wanted,
            "q": q,
            "line": [(key, NAMES[key], overall[key]) for key in STANDS],
            "chips": [(key, NAMES[key], counts[key]) for key in STANDS],
            "matched": len(matched),
            "total": len(plan.standing),
            "guides": len(at.shelf.current()),
            "checked": len(plan.standing) - overall["unchecked"],
            "decided": plan.decided,
            "found": len(kept),
            "most": MOST,
            # Only the rows on the page are looked up one by one.
            "shown": [(obligation, at.row_of(obligation.requirement), STANDS[::-1].index(stand)) for obligation, stand in kept[:MOST]],
        },
    )


@router.get("/guides")
def guides_page(request: Request, at: At, refused: str = "", replaced: bool = False):
    """The shelf. Nothing is opened to draw it: the page counts and the numbers are looked up for all of them at once."""
    everything, current, plan, pages_in = at.store.guides(), at.shelf.current(), the_plan(at), at.store.guide_pages()
    newer = {guide.replaces: guide for guide in everything if guide.replaces}
    rows = [(g, pages_in.get(g.document_id, 0), plan.numbers.get(g.document_id), newer.get(g.document_id)) for g in (everything if replaced else current)]
    return at.render(request, "guides.html", {"rows": rows, "refused": refused, "replaced": replaced, "hidden": len(everything) - len(current)})


@router.post("/guides")
def add_guide(at: At, file: UploadFile):
    """Screen the upload, then say what it is to the shelf. Nothing is read into obligations yet."""
    name, body = Path(file.filename or "upload.pdf").name, file.file.read(SCREEN.largest + 1)
    try:
        document = SCREEN.screen(name, body)
    except Refused as refusal:
        return RedirectResponse(f"/guides?refused={url_quote(f'{name}: {refusal}')}", 303)
    arrival, match = at.shelf.arrival(document)
    if arrival is Arrival.HELD:
        return RedirectResponse(f"/guides/{document.id}", 303)
    (at.data / "guides").mkdir(parents=True, exist_ok=True)
    (at.data / "guides" / name).write_bytes(body)
    if arrival is Arrival.LOOKS_LIKE:
        at.store.save_document(document)  # held, but not on the shelf until she answers
        return RedirectResponse(f"/guides/{document.id}/arrival?like={match.document_id}", 303)
    at.shelf.add(document)
    return RedirectResponse(f"/guides/{document.id}", 303)


@router.get("/guides/{document_id}/arrival")
def arrival_page(request: Request, at: At, document_id: str, like: str):
    document, match = at.store.document(document_id), at.store.guide(like)
    if document is None or match is None:
        raise HTTPException(404, "no such upload")
    return at.render(request, "guide_arrival.html", {"document": document, "match": match, "pages": len(at.store.document(match.document_id).pages)})


@router.post("/guides/{document_id}/arrival")
def answer_arrival(at: At, document_id: str, like: str = Form(), answer: str = Form()):
    document, match = at.store.document(document_id), at.store.guide(like)
    if document is None or match is None:
        raise HTTPException(404, "no such upload")
    at.shelf.add(document, replaces=match if answer == "replace" else None)
    return RedirectResponse(f"/guides/{document_id}", 303)


@router.post("/guides/{document_id}/read")
def read_guide(at: At, document_id: str):
    guide_or_404(at, document_id)
    at.readings.start(document_id)
    return RedirectResponse(f"/guides/{document_id}", 303)


@router.get("/guides/{document_id}")
def guide_page(request: Request, at: At, document_id: str, filter: str = "plan", q: str = "", section: str = ""):
    store, guide = at.store, guide_or_404(at, document_id)
    document, extraction = store.document(document_id), store.extraction(document_id, Extraction)
    context = {
        "guide": guide,
        "document": document,
        "newer": at.shelf.replaced_by(guide),
        "older": store.guide(guide.replaces) if guide.replaces else None,
        "filter": filter,
        "q": q,
        "section": section,
        "reading": at.readings.running(document_id),
        "progress": at.readings.progress(document_id),
        "stopped": at.readings.stopped(document_id),
        "no_key": at.no_key(),
    }
    if extraction is None:
        return at.render(request, "guide.html", {**context, "read": False, "passages": len(Sectioner().passages(document))})

    blocks = blocks_of(store, at.shelf, guide, document, extraction, at.row_of)
    words = q.lower().split()
    wanted = filter if filter in FILTERS or filter in PILES else "plan"
    everything = [entry for block in blocks for entry in block.entries]
    chips = [(key, name, sum(e.matches(key, ()) for e in everything)) for key, name in FILTERS.items() if key != "new" or guide.replaces]
    piles = {key: [b for b in blocks if b.pile == key] for key in PILES}
    ledger = Ledger.of(document, extraction)
    if wanted in PILES:
        shown, outline = [(block, block.entries) for block in piles[wanted]], []
    else:
        kept = [(block, tuple(e for e in block.entries if e.matches(wanted, words))) for block in blocks]
        kept = [(block, entries) for block, entries in kept if entries]
        outline = _outline(kept)
        shown = [(block, entries) for block, entries in kept if not section or block.section.heading == section]
    return at.render(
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
