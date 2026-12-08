"""The web pages: home, review, export.

Routes are thin. Objects are wired once in `create_app`, and each route calls one method.
The pages are rendered on the server; there is no front-end project.
"""

from __future__ import annotations

import csv
import io
import os
import re
import threading
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote as url_quote

from fastapi import FastAPI, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from readily.assess import Assessor
from readily.domain import Citation, Decision, Document, Finding, Requirement, Verdict
from readily.ingest import POLICY_SECTIONS, PdfLoader, Sectioner
from readily.library import Library
from readily.model import ClaudeModel
from readily.review import ComplianceReview
from readily.search import Glossary, KeywordRetriever, PinnedPolicies, likely_policies
from readily.sources import Extraction, QuestionnaireParser
from readily.store import Store
from readily.verify import QuoteVerifier

# The tool never says "compliant". It says what it found; the analyst decides.
LABELS = {
    Verdict.MET: "Evidence found",
    Verdict.PARTIAL: "Partly found",
    Verdict.NOT_FOUND: "Not found",
    Verdict.CONFLICT: "Conflict",
}
PENDING = {"error": "Could not assess", "waiting": "Waiting", "not_run": "Not run yet"}
FILTERS = ("todo", "met", "partial", "not_found", "conflict", "error", "all")
NO_KEY = "No model key is set. Add ANTHROPIC_API_KEY to .env, restart, then press Run."

_LETTER = re.compile(r"APL\s*(\d{2})\s*-\s*(\d{3})")


@dataclass(frozen=True)
class Row:
    """One requirement as the review page shows it."""

    requirement: Requirement
    finding: Finding | None
    decisions: tuple[Decision, ...]  # oldest first; the last one is in force
    error: str | None
    waiting: bool

    @property
    def decided(self) -> bool:
        return bool(self.decisions)

    @property
    def verdict(self) -> Verdict | None:
        """Her last decision if she has made one, otherwise what the tool found."""
        if self.decisions:
            return self.decisions[-1].verdict
        return self.finding.verdict if self.finding else None

    @property
    def key(self) -> str:
        if self.verdict:
            return self.verdict.value
        if self.error:
            return "error"
        return "waiting" if self.waiting else "not_run"

    @property
    def status(self) -> str:
        return LABELS[self.verdict] if self.verdict else PENDING[self.key]

    def matches(self, wanted: str) -> bool:
        return wanted == "all" or (wanted == "todo" and not self.decided) or wanted == self.key


class Runs:
    """Reviews being assessed in the background, and the rows that failed."""

    def __init__(self, store: Store, review: Callable[[str], ComplianceReview]):
        self._store = store
        self._review = review
        self._running: set[str] = set()
        self._errors: dict[str, str] = {}
        self._blocked: dict[str, str] = {}

    def start(self, document_id: str) -> None:
        """Assess every row that has no finding yet. Safe to call again: finished rows are kept."""
        if document_id in self._running:
            return
        try:
            review = self._review(document_id)
        except RuntimeError as error:
            self._blocked[document_id] = str(error)
            return
        self._blocked.pop(document_id, None)
        self._running.add(document_id)
        threading.Thread(target=self._work, args=(document_id, review), daemon=True).start()

    def running(self, document_id: str) -> bool:
        return document_id in self._running

    def blocked(self, document_id: str) -> str | None:
        return self._blocked.get(document_id)

    def error(self, requirement_id: str) -> str | None:
        return self._errors.get(requirement_id)

    def _work(self, document_id: str, review: ComplianceReview) -> None:
        try:
            for requirement in self._store.extraction(document_id, Extraction).requirements:
                if self._store.finding(requirement.id):
                    continue
                try:
                    review.finding_for(requirement)
                    self._errors.pop(requirement.id, None)
                except Exception as error:  # one failed row must not stop the rest, or pass as "not found"
                    self._errors[requirement.id] = str(error)
        finally:
            self._running.discard(document_id)


def form_review(store: Store, library: Library, document_id: str) -> ComplianceReview:
    """The reviewer for one Submission Review Form, with the real model and that review's pinned policies."""
    if not os.environ.get("ANTHROPIC_API_KEY"):
        raise RuntimeError(NO_KEY)
    pinned = PinnedPolicies(store, store.pins(document_id)).passages()
    assessor = Assessor(
        KeywordRetriever(store), ClaudeModel(), QuoteVerifier(store.document), Glossary(store), pinned=pinned
    )
    return ComplianceReview(QuestionnaireParser(), assessor, store, library)


def create_app(
    store: Store, data: Path = Path("data"), review: Callable[[str], ComplianceReview] | None = None
) -> FastAPI:
    app = FastAPI(title="Readily · Every answer, proven on the page")
    here = Path(__file__).parent
    app.mount("/static", StaticFiles(directory=here / "static"), name="static")
    pages = Jinja2Templates(directory=here / "templates")
    library = Library(store, Sectioner(keep=POLICY_SECTIONS))
    runs = Runs(store, review or (lambda document_id: form_review(store, library, document_id)))
    pages.env.globals["cite"] = lambda citation: cite(store, citation)
    pages.env.globals["asset"] = lambda name: asset(here / "static", name)

    def rows_of(document_id: str) -> list[Row]:
        extraction = store.extraction(document_id, Extraction)
        if extraction is None:
            raise HTTPException(404, "no such review")
        waiting = runs.running(document_id)
        return [
            Row(r, (store.finding(r.id) or (None,))[0], tuple(store.decisions(r.id)), runs.error(r.id), waiting)
            for r in extraction.requirements
        ]

    @app.get("/")
    def home(request: Request, note: str = ""):
        policies = library.current()
        reviews = [(d, rows_of(d.id)) for d in store.reviews()]
        return pages.TemplateResponse(request, "home.html", {
            "note": note,
            "policies": len(policies),
            "medi_cal": sum("Medi-Cal" in p.policy.programs for p in policies),
            "reviews": [(d, len(rows), sum(r.decided for r in rows)) for d, rows in reviews],
        })

    @app.post("/policies")
    def add_policies(files: list[UploadFile]):
        outcomes: Counter[str] = Counter()
        for upload in files:
            document = PdfLoader().load(save_upload(upload, data / "policies"))
            outcomes["skipped (no policy header)" if document.policy is None else library.add(document).value] += 1
        note = ", ".join(f"{count} {outcome}" for outcome, count in outcomes.items())
        return RedirectResponse(f"/policies?note={url_quote(note)}", 303)

    @app.get("/policies")
    def policies_page(request: Request, program: str = "all", note: str = ""):
        current = library.current()
        medi_cal = [p for p in current if "Medi-Cal" in p.policy.programs]
        other = [p for p in current if "Medi-Cal" not in p.policy.programs]
        return pages.TemplateResponse(request, "policies.html", {
            "note": note,
            "program": program,
            "policies": {"medi-cal": medi_cal, "other": other}.get(program, current),
            "chips": [("all", "All", len(current)), ("medi-cal", "Medi-Cal", len(medi_cal)), ("other", "Other programs", len(other))],
        })

    @app.get("/policies/{document_id}")
    def policy_page(request: Request, document_id: str):
        document = store.document(document_id)
        if document is None or document.policy is None:
            raise HTTPException(404, "no such policy")
        return pages.TemplateResponse(request, "policy.html", {
            "document": document,
            "current": store.is_current(document_id),
            # What is searched for evidence, as (section, page), in reading order.
            "outline": list(dict.fromkeys((p.section, p.page) for p in store.passages_of(document_id))),
            "has_file": file_of(data, document) is not None,
        })

    @app.post("/reviews")
    def new_review(file: UploadFile):
        document = PdfLoader().load(save_upload(file, data / "forms"))
        extraction = QuestionnaireParser().requirements(document)
        if not extraction.requirements:
            return back_home(f"{document.name}: no questions found. Only Submission Review Forms are read here for now.")
        store.save_document(document)
        store.save_extraction(document.id, extraction)
        return RedirectResponse(f"/reviews/{document.id}/pins", 303)  # one question before the run starts

    @app.get("/reviews/{document_id}/pins")
    def pins_page(request: Request, document_id: str, note: str = ""):
        rows = rows_of(document_id)
        votes = likely_policies((r.requirement.text for r in rows), KeywordRetriever(store))
        suggestions = [(store.document(d).policy, count) for d, count in votes.most_common(3)]
        started = any(r.finding for r in rows) or bool(store.pins(document_id))
        # Before she has chosen, tick the policy most questions point at, if at least half do.
        lead = [policy.number for policy, count in suggestions[:1] if count * 2 >= len(rows)]
        pinned = store.pins(document_id) if started else lead
        return pages.TemplateResponse(request, "pins.html", {
            "document": store.document(document_id),
            "note": note,
            "suggestions": suggestions,
            "pinned": pinned,
            "extra": ", ".join(n for n in pinned if n not in {policy.number for policy, _ in suggestions}),
            "total": len(rows),
            "started": started,
        })

    @app.post("/reviews/{document_id}/pins")
    def save_pins(document_id: str, numbers: list[str] = Form([]), more: str = Form("")):
        wanted = [*numbers, *(n.strip() for n in more.split(",") if n.strip())]
        missing = PinnedPolicies(store, wanted).missing()
        if missing:
            note = url_quote(f"Not in the library: {', '.join(missing)}. Nothing was changed.")
            return RedirectResponse(f"/reviews/{document_id}/pins?note={note}", 303)
        store.save_pins(document_id, dict.fromkeys(wanted))
        runs.start(document_id)
        return RedirectResponse(f"/reviews/{document_id}", 303)

    @app.get("/reviews/{document_id}")
    def review_page(request: Request, document_id: str, filter: str = "todo", row: str = ""):
        rows = rows_of(document_id)
        shown = [r for r in rows if r.matches(filter)]
        current = next((r for r in rows if r.requirement.id == row), shown[0] if shown else None)
        ids = [r.requirement.id for r in shown]
        at = ids.index(current.requirement.id) if current and current.requirement.id in ids else -1
        counts = Counter(r.key for r in rows) | Counter(todo=sum(not r.decided for r in rows), all=len(rows))
        return pages.TemplateResponse(request, "review.html", {
            "document": store.document(document_id),
            "rows": shown,
            "current": current,
            "previous": ids[at - 1] if at > 0 else None,
            "following": ids[at + 1] if 0 <= at < len(ids) - 1 else None,
            "filter": filter,
            "chips": [(f, LABELS.get(_verdict(f)) or {"todo": "To do", "error": "Could not assess", "all": "All"}[f], counts[f]) for f in FILTERS],
            "read": sum(r.finding is not None for r in rows),
            "total": len(rows),
            "running": runs.running(document_id),
            "blocked": runs.blocked(document_id),
            "notice": predates_notice(store, rows),
            "pinned": [d.policy.number for d in PinnedPolicies(store, store.pins(document_id)).documents()],
            "verdicts": LABELS,
        })

    @app.post("/reviews/{document_id}/run")
    def run(document_id: str):
        runs.start(document_id)
        return RedirectResponse(f"/reviews/{document_id}", 303)

    @app.post("/reviews/{document_id}/rows/{requirement_id}/decision")
    def decide(document_id: str, requirement_id: str, verdict: Verdict = Form(), note: str = Form(""), filter: str = Form("todo")):
        store.record_decision(Decision(requirement_id, verdict, note.strip(), datetime.now(UTC)))
        rows = rows_of(document_id)
        at = next(i for i, r in enumerate(rows) if r.requirement.id == requirement_id)
        undecided = (r.requirement.id for r in rows[at + 1 :] + rows[:at] if not r.decided)
        return RedirectResponse(f"/reviews/{document_id}?filter={filter}&row={next(undecided, requirement_id)}", 303)

    @app.post("/terms")
    def confirm_term(term: str = Form(), equivalent: str = Form(), back: str = Form("/")):
        if term.strip() and equivalent.strip():
            Glossary(store).confirm(term.strip(), equivalent.strip())
        return RedirectResponse(back, 303)

    @app.get("/documents/{document_id}/pages/{number}")
    def page(request: Request, document_id: str, number: int, quote: str = ""):
        document = store.document(document_id)
        text = document.page(number) if document else None
        if text is None:
            raise HTTPException(404, "no such page")
        return pages.TemplateResponse(request, "page.html", {
            "document": document,
            "number": number,
            "parts": split_at(text, quote),
            "has_file": file_of(data, document) is not None,
        })

    @app.get("/documents/{document_id}/file")
    def file(document_id: str):
        document = store.document(document_id)
        path = file_of(data, document) if document else None
        if path is None:
            raise HTTPException(404, "the file is not on this machine")
        return FileResponse(path, media_type="application/pdf")

    @app.get("/reviews/{document_id}/export")
    def export_page(request: Request, document_id: str):
        rows = rows_of(document_id)
        return pages.TemplateResponse(request, "export.html", {
            "document": store.document(document_id),
            "total": len(rows),
            "decided": sum(r.decided for r in rows),
            "gaps": sum(r.decided and r.verdict is not Verdict.MET for r in rows),
        })

    @app.get("/reviews/{document_id}/export.csv")
    def export_csv(document_id: str):
        body = gap_list(store, rows_of(document_id))
        return Response(body, media_type="text/csv", headers={"Content-Disposition": 'attachment; filename="gap-list.csv"'})

    return app


def _verdict(name: str) -> Verdict | None:
    return Verdict(name) if name in Verdict._value2member_map_ else None


def asset(folder: Path, name: str) -> str:
    """A static file's address, changing whenever the file does, so a browser never shows a stale copy."""
    return f"/static/{name}?v={int((folder / name).stat().st_mtime)}"


def back_home(note: str) -> RedirectResponse:
    return RedirectResponse(f"/?note={url_quote(note)}", 303)


def save_upload(upload: UploadFile, folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / Path(upload.filename or "upload.pdf").name
    target.write_bytes(upload.file.read())
    return target


def file_of(data: Path, document: Document) -> Path | None:
    """The PDF a document was loaded from, if it is still under the data folder."""
    return next(iter(data.rglob(Path(document.name).name)), None) if data.exists() else None


def cite(store: Store, citation: Citation) -> str:
    """ "GG.1503, page 3" """
    document = store.document(citation.document_id)
    name = document.policy.number if document and document.policy else document.name if document else "unknown"
    return f"{name}, page {citation.page}"


def split_at(text: str, quote: str) -> tuple[str, str, str]:
    """The page as (before, quote, after).

    The verifier returns a quote in the page's own wording, so a plain find is enough.
    """
    start = text.find(quote) if quote else -1
    if start < 0:
        return text, "", ""
    return text[:start], quote, text[start + len(quote) :]


def letters_in(text: str) -> set[str]:
    return {f"APL {year}-{number}" for year, number in _LETTER.findall(text)}


def predates_notice(store: Store, rows: list[Row]) -> str | None:
    """A warning when the policy most quoted does not cite the letter the form is about."""
    asked = Counter(letter for r in rows for letter in letters_in(r.requirement.reference))
    quoted = Counter(d for r in rows if r.finding for d in r.finding.cited_documents)
    if not asked or not quoted:
        return None
    letter = asked.most_common(1)[0][0]
    policy = store.document(quoted.most_common(1)[0][0])
    cited = set().union(*(letters_in(page) for page in policy.pages)) if policy else set()
    if not cited or letter in cited:
        return None
    name = policy.policy.number if policy.policy else policy.name
    return f"{name} cites {', '.join(sorted(cited))} and not {letter}. It may predate the letter, so expect gaps."


def gap_list(store: Store, rows: list[Row]) -> str:
    """Every decided row that is not fully evidenced, one line per claim. Undecided rows are listed as such."""
    out = io.StringIO()
    sheet = csv.writer(out)
    sheet.writerow(["question", "requirement", "decided", "verdict", "claim", "claim state", "source", "quote", "note"])
    for row in rows:
        if row.decided and row.verdict is Verdict.MET:
            continue
        note = row.decisions[-1].note if row.decided else ""
        head = [row.requirement.label, row.requirement.text, "yes" if row.decided else "no", row.status]
        for claim in row.finding.claims if row.finding else ():
            proof = claim.evidence or claim.conflict
            state = "found" if claim.evidence else "conflict" if claim.conflict else "not found"
            sheet.writerow([*head, claim.text, state, cite(store, proof) if proof else "", proof.quote if proof else "", note])
        if not row.finding:
            sheet.writerow([*head, "", "", "", "", note])
    return out.getvalue()
