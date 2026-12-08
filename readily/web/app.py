"""The web pages: home, review, export.

Routes are thin. Objects are wired once in `create_app`, and each route calls one method.
The pages are rendered on the server; there is no front-end project.
"""

from __future__ import annotations

import csv
import io
import logging
import os
import re
import threading
from collections import Counter
from collections.abc import Callable, Collection
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote as url_quote

from fastapi import FastAPI, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from readily import wiring
from readily.config import DATA, SETTINGS
from readily.core.commitments import quoted_by
from readily.core.guides import Shelf, source_of
from readily.core.ingest import PdfLoader
from readily.core.library import Library
from readily.core.review import ComplianceReview, assess_all
from readily.core.screen import FormScreen, Refused
from readily.core.search import Glossary, KeywordRetriever, PinnedPolicies, likely_policies
from readily.core.sources import Extraction, QuestionnaireParser
from readily.core.verify import find_ignoring_layout, locate
from readily.domain import Citation, Decision, Document, Finding, Guide, PolicyHeader, Requirement, Verdict
from readily.errors import ReadilyError, report, said
from readily.infra.store import Store
from readily.web.activity import Activity, add_activity_route, name_of
from readily.web.commitments import add_commitment_routes
from readily.web.errors import add_error_pages
from readily.web.guides import GuideReader, Readings, add_guide_routes, scopes_of
from readily.web.remembered import Remembered

log = logging.getLogger(__name__)

# The tool never says "compliant". It says what it found; the analyst decides.
LABELS = {
    Verdict.MET: "Evidence found",
    Verdict.PARTIAL: "Partly found",
    Verdict.NOT_FOUND: "Not found",
    Verdict.CONFLICT: "Conflict",
}
PENDING = {"error": "Could not assess", "waiting": "Waiting", "not_run": "Not run yet"}
VIEWS = ("decide", "summary")  # a review has two parts that are never mixed: the rows still to decide, and what she decided
# What a decided row asks of the policy owners, in Alex's words: flag what needs to be written or updated.
ACTIONS = {Verdict.NOT_FOUND: "write", Verdict.PARTIAL: "update", Verdict.CONFLICT: "fix"}
NO_KEY = "No model key is set. Add ANTHROPIC_API_KEY to .env, restart, then press Run."
NO_POLICIES = "Add your policies first. A form is checked against them."
UNDER_WAY = 4  # how many Guides, and how many questionnaires, the home page lists; the rest are on their own pages
SECONDS_A_QUESTION = 15  # measured on the real form, 8 Dec 2026: 64 questions, four at a time, about 4 minutes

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


class Runs:
    """Reviews being assessed in the background, and the rows that failed."""

    def __init__(
        self,
        store: Store,
        review: Callable[[str], ComplianceReview],
        workers: int = 1,
        requirements: Callable[[str], list[Requirement]] | None = None,
        activity: Activity | None = None,
    ):
        self._store = store
        self._activity = activity or Activity()  # where a run says how far it has got, for every page to show
        self._review = review
        self._workers = workers  # questions assessed at once
        self._requirements = requirements or (lambda document_id: store.extraction(document_id, Extraction).requirements)
        self._queued: set[str] = set()  # rows waiting for their turn or being assessed
        self._running: set[str] = set()
        self._errors: dict[str, str] = {}
        self._blocked: dict[str, str] = {}

    def start(self, document_id: str, only: Collection[str] | None = None) -> None:
        """Assess every row that has no finding yet, or only the rows with these ids.

        Safe to call again: finished rows are kept.
        """
        if document_id in self._running:
            return
        try:
            review = self._review(document_id)
        except (RuntimeError, ReadilyError) as error:  # no key, or a model that cannot be set up: say so beside the Run button
            self._blocked[document_id] = said(error)
            self._task(document_id).stop(said(error))
            log.warning("review %s was not started: %s", document_id[:8], error)
            return
        self._blocked.pop(document_id, None)
        self._running.add(document_id)
        threading.Thread(target=self._work, args=(document_id, review, only), daemon=True).start()

    def _task(self, document_id: str):
        return self._activity.start(f"review:{document_id}", "Checking", "Checked", name_of(self._store, document_id), f"/reviews/{document_id}", "rows")

    def running(self, document_id: str) -> bool:
        return document_id in self._running

    def waiting(self, requirement_id: str) -> bool:
        return requirement_id in self._queued

    def blocked(self, document_id: str) -> str | None:
        return self._blocked.get(document_id)

    def error(self, requirement_id: str) -> str | None:
        return self._errors.get(requirement_id)

    def _work(self, document_id: str, review: ComplianceReview, only: Collection[str] | None) -> None:
        waiting: list[Requirement] = []
        task = self._task(document_id)
        try:
            wanted = [r for r in self._requirements(document_id) if only is None or r.id in only]
            waiting = [r for r in wanted if not self._store.finding(r.id)]
            self._queued |= {r.id for r in waiting}
            task.total = len(waiting)
            log.info("review %s: assessing %d rows, %d at a time", document_id[:8], len(waiting), self._workers)
            for result in assess_all(review.finding_for, waiting, self._workers):
                self._queued.discard(result.requirement.id)
                task.step(failed=bool(result.error))
                if result.error:  # one failed row does not stop the rest, and never passes as "not found"
                    self._errors[result.requirement.id] = result.error
                else:
                    self._errors.pop(result.requirement.id, None)
            task.finish()
            log.info("review %s: finished, %d of %d rows could not be assessed", document_id[:8], task.failed, len(waiting))
        except Exception as error:  # the run itself failed, not one row of it. A thread that dies silently looks like a run that never ends
            why = report(log, f"review {document_id[:8]} stopped", error)
            self._blocked[document_id] = f"The run stopped: {why}. Finished rows are kept. Press Run to go on."
            self._queued -= {r.id for r in waiting}
            task.stop(why)
        finally:
            self._running.discard(document_id)


def form_review(store: Store, library: Library, document_id: str, parts: Collection[str] = ()) -> ComplianceReview:
    """The reviewer for one form or one Guide, with the real models and that review's pinned policies."""
    if not os.environ.get("ANTHROPIC_API_KEY"):
        raise RuntimeError(NO_KEY)
    assessor = wiring.assessor(store, store.pins(document_id), parts)
    return ComplianceReview(QuestionnaireParser(), assessor, store, library)


def create_app(
    store: Store,
    data: Path = DATA,
    review: Callable[[str], ComplianceReview] | None = None,
    parts: Collection[str] = (),
    workers: int = SETTINGS.review_workers,
    reader: Callable[[], GuideReader] | None = None,
) -> FastAPI:
    app = FastAPI(title="Readily · Every answer, proven on the page")
    here = Path(__file__).parent
    app.mount("/static", StaticFiles(directory=here / "static"), name="static")
    pages = Jinja2Templates(directory=here / "templates")
    add_error_pages(app, pages)

    @app.middleware("http")
    async def always_current(request: Request, call_next):
        """A page shows counts that change, so a browser must ask for it again: on Back, and every other time."""
        response = await call_next(request)
        if not request.url.path.startswith("/static"):
            response.headers["Cache-Control"] = "no-store"
        return response

    library = wiring.library(store)
    library.fill_commitments()  # a library loaded before commitments existed is read into them now; it takes under a second
    # The real reviewer needs a key. Say so before she starts, not after.
    no_key = lambda: NO_KEY if review is None and not os.environ.get("ANTHROPIC_API_KEY") else None  # noqa: E731
    shelf = Shelf(store)

    def requirements_of(document_id: str) -> list[Requirement]:
        """A review's rows: a form's questions, or a Guide's obligations on the plan."""
        extraction = store.extraction(document_id, Extraction)
        if extraction is None:
            raise HTTPException(404, "no such review")
        guide = store.guide(document_id) is not None
        return [r for r in extraction.requirements if not guide or r.actor == "plan"]

    activity = Activity()
    add_activity_route(app, activity)
    runs = Runs(store, review or (lambda document_id: form_review(store, library, document_id, parts)), workers, requirements_of, activity)
    screen = FormScreen(PdfLoader(), QuestionnaireParser())
    pages.env.globals["cite"] = lambda citation: cite(store, citation)
    pages.env.globals["asset"] = lambda name: asset(here / "static", name)
    pages.env.globals["commitment_of"] = lambda citation: next(iter(quoted_by(store.commitments_of(citation.document_id), citation)), None)

    def row_of(requirement: Requirement) -> Row:
        found = store.finding(requirement.id)
        return Row(requirement, found[0] if found else None, tuple(store.decisions(requirement.id)), runs.error(requirement.id), runs.waiting(requirement.id))

    def rows_of(document_id: str) -> list[Row]:
        return [row_of(requirement) for requirement in requirements_of(document_id)]

    def guide_reader() -> GuideReader:
        if not os.environ.get("ANTHROPIC_API_KEY"):
            raise RuntimeError(NO_KEY)
        return wiring.guide_reader(store)

    remembered = Remembered(store)
    relied = add_commitment_routes(app, pages, store, data, file_of, remembered)
    guide_totals = add_guide_routes(app, pages, store, data, shelf, Readings(store, reader or guide_reader, activity), row_of, no_key, LABELS, remembered)

    def questionnaires() -> list[tuple[Document, int, int, int]]:
        """Every questionnaire with its (questions, checked, decided), newest first. Two queries, however many there are."""

        def count() -> list[tuple[Document, int, int, int]]:
            found, decided = store.found(), store.decided()
            listed = []
            for form in store.reviews():
                ids = [question.id for question in store.extraction(form.id, Extraction).requirements]
                listed.append((form, len(ids), sum(i in found or i in decided for i in ids), sum(i in decided for i in ids)))
            return listed

        return remembered("questionnaires", count)

    def minutes_for(rows: int) -> int:
        return max(1, round(rows * SECONDS_A_QUESTION / workers / 60))

    def scopes(document_id: str) -> list[tuple[str, str, frozenset[str]]]:
        """The parts of a Guide she can choose to check, each as the ids of its rows not yet assessed."""
        waiting = {r.requirement.id for r in rows_of(document_id) if r.finding is None}
        return scopes_of(shelf, store.guide(document_id), store.extraction(document_id, Extraction), waiting)

    def traced(requirement: Requirement) -> tuple[Guide, int, list[Row]] | None:
        """The Guide page a form question cites, and what was read from it and decided there."""
        cited = source_of(requirement, shelf.current())
        if cited is None:
            return None
        extraction = store.extraction(cited.document_id, Extraction)
        read = [r for r in extraction.requirements if r.source.page == cited.page and r.actor == "plan"] if extraction else []
        return store.guide(cited.document_id), cited.page, [row_of(r) for r in read]

    def found_before(rows: list[Row]) -> list[tuple[PolicyHeader, str]]:
        """Policies that already gave evidence for the Guide pages these questions cite."""
        cited: Counter[str] = Counter()
        names: dict[str, str] = {}
        for row in rows:
            source = traced(row.requirement)
            for obligation in source[2] if source else ():
                for document_id in obligation.finding.cited_documents if obligation.finding else ():
                    cited[document_id] += 1
                    names[document_id] = source[0].short_name
        policies = [(store.document(d), count, names[d]) for d, count in cited.most_common(3)]
        return [(d.policy, f"evidence found here while checking {name}") for d, count, name in policies if d and d.policy]

    def earlier_decision(guide: Guide | None, requirement: Requirement) -> tuple[str, Verdict] | None:
        """What she decided for the same sentence in the edition this Guide replaced."""
        before = shelf.earlier(guide, requirement) if guide and guide.replaces else None
        decisions = store.decisions(before.id) if before else []
        return (store.guide(guide.replaces).edition, decisions[-1].verdict) if decisions else None

    @app.get("/healthz", include_in_schema=False)
    def health():
        """For the host: the app is up and its database answers."""
        store.version()
        return {"ok": True}

    @app.get("/changes", include_in_schema=False)
    def changes():
        """A mark that moves whenever anything is written. A page that shows counts asks for it, and loads its counts again when it has moved."""
        return {"version": "-".join(map(str, store.version()))}

    @app.get("/")
    def home(request: Request, note: str = "", refused: str = ""):
        policies, forms = library.current(), questionnaires()
        return pages.TemplateResponse(
            request,
            "home.html",
            {
                "note": note,
                "refused": refused,  # why the last upload was not taken as a form
                "commitments": sum(store.commitment_counts().values()),
                "guides": guide_totals(UNDER_WAY),
                "policies": len(policies),
                "medi_cal": sum("Medi-Cal" in p.policy.programs for p in policies),
                # The newest few of each are on the page; every one of them is a click away.
                "reviews": forms[:UNDER_WAY],
                "asked": {"forms": len(forms), "questions": sum(f[1] for f in forms), "decided": sum(f[3] for f in forms)},
            },
        )

    @app.get("/reviews")
    def reviews_page(request: Request):
        """Every questionnaire on file and how far each has got."""
        return pages.TemplateResponse(request, "reviews.html", {"rows": questionnaires()})

    @app.post("/policies")
    def add_policies(files: list[UploadFile]):
        outcomes: Counter[str] = Counter()
        for upload in files:
            path = save_upload(upload, data / "policies")
            try:
                document = PdfLoader().load(path)
            except Exception as error:  # the PDF reader raises many kinds; to her they all mean this file is not a policy
                path.unlink(missing_ok=True)
                log.warning("policy upload %s could not be read: %s", path.name, said(error))
                outcomes["skipped (not a readable PDF)"] += 1
                continue
            outcomes["skipped (no policy header)" if document.policy is None else library.add(document).value] += 1
        note = ", ".join(f"{count} {outcome}" for outcome, count in outcomes.items())
        log.info("policies added: %s", note or "none")
        return RedirectResponse(f"/policies?note={url_quote(note)}", 303)

    @app.get("/policies")
    def policies_page(request: Request, program: str = "all", note: str = ""):
        current = library.current()
        medi_cal = [p for p in current if "Medi-Cal" in p.policy.programs]
        other = [p for p in current if "Medi-Cal" not in p.policy.programs]
        return pages.TemplateResponse(
            request,
            "policies.html",
            {
                "note": note,
                "program": program,
                "policies": {"medi-cal": medi_cal, "other": other}.get(program, current),
                "commitments": store.commitment_counts(),
                "relied": {document_id: len(ids) for document_id, ids in relied().items()},
                "chips": [("all", "All", len(current)), ("medi-cal", "Medi-Cal", len(medi_cal)), ("other", "Other programs", len(other))],
            },
        )

    @app.post("/reviews")
    def new_review(file: UploadFile):
        """Screen the upload; keep it only if it is a form. Nothing is written for a refused file."""
        name, body = Path(file.filename or "upload.pdf").name, file.file.read(screen.largest + 1)
        if not library.current():
            return refuse(NO_POLICIES)
        try:
            accepted = screen.screen(name, body)
        except Refused as refusal:
            return refuse(f"{name}: {refusal}")
        document = accepted.document
        if store.extraction(document.id, Extraction) is None:  # the same file again opens its review as it stands
            (data / "forms").mkdir(parents=True, exist_ok=True)
            (data / "forms" / name).write_bytes(body)
            store.save_document(document)
            store.save_extraction(document.id, accepted.extraction)
        return RedirectResponse(f"/reviews/{document.id}/pins", 303)  # she sees what was read before anything runs

    @app.get("/reviews/{document_id}/pins")
    def pins_page(request: Request, document_id: str, note: str = ""):
        rows = rows_of(document_id)
        guide = store.guide(document_id)
        votes = likely_policies((r.requirement.text for r in rows), KeywordRetriever(store))
        suggestions = [(store.document(d).policy, f"{count} of {len(rows)} turn up here", count) for d, count in votes.most_common(3)]
        # What she found while checking the Guide this form cites comes first: she searched once already.
        known = {policy.number for policy, _, _ in suggestions}
        earlier = [(policy, note, 0) for policy, note in found_before(rows) if policy.number not in known]
        suggestions = earlier + suggestions
        started = any(r.finding for r in rows) or bool(store.pins(document_id))
        # Before she has chosen, tick the policy most questions point at, if at least half do.
        lead = [policy.number for policy, _, count in suggestions if count * 2 >= len(rows)][:1]
        pinned = store.pins(document_id) if started else lead
        waiting = sum(r.finding is None for r in rows)
        return pages.TemplateResponse(
            request,
            "pins.html",
            {
                "document": store.document(document_id),
                "note": note,
                "no_key": no_key(),
                "first": [r.requirement for r in rows[:3]],  # enough for her to see it is her form
                "minutes": minutes_for(waiting),
                "suggestions": suggestions,
                "pinned": pinned,
                "extra": ", ".join(n for n in pinned if n not in {policy.number for policy, _, _ in suggestions}),
                "guide": guide,
                "scopes": [(key, name, len(ids), minutes_for(len(ids))) for key, name, ids in scopes(document_id)] if guide else [],
                "total": len(rows),
                "started": started,
            },
        )

    @app.post("/reviews/{document_id}/pins")
    def save_pins(document_id: str, numbers: list[str] = Form([]), more: str = Form(""), scope: str = Form("")):
        wanted = [*numbers, *(n.strip() for n in more.split(",") if n.strip())]
        missing = PinnedPolicies(store, wanted).missing()
        if missing:
            note = url_quote(f"Not in the library: {', '.join(missing)}. Nothing was changed.")
            return RedirectResponse(f"/reviews/{document_id}/pins?note={note}", 303)
        store.save_pins(document_id, dict.fromkeys(wanted))
        chosen = {key: ids for key, _, ids in scopes(document_id)} if store.guide(document_id) else {}
        runs.start(document_id, only=chosen.get(scope))  # a Guide runs the part she chose; a form runs whole
        return RedirectResponse(f"/reviews/{document_id}", 303)

    @app.get("/reviews/{document_id}")
    def review_page(request: Request, document_id: str, view: str = "", filter: str = "all", row: str = ""):
        """One review, in two parts: Decide holds the rows she has not decided, Summary the ones she has.

        A row asked for by its id opens in the part it belongs to, so a link to a row never has to know which.
        """
        rows = rows_of(document_id)
        picked = next((r for r in rows if r.requirement.id == row), None)
        left = sum(not r.decided for r in rows)
        if picked:
            summary = picked.decided
        elif view in VIEWS:
            summary = view == "summary"
        else:
            summary = bool(rows) and not left  # nothing is left to decide, so she lands on what she decided
        mine = [r for r in rows if r.decided == summary]
        counts = Counter(r.key for r in mine)
        kinds = [verdict.value for verdict in LABELS] + [kind for kind in PENDING if counts[kind]]
        wanted = filter if filter in kinds else "all"
        shown = [r for r in mine if wanted in ("all", r.key)]
        current = picked or (shown[0] if shown else None)
        ids = [r.requirement.id for r in shown]
        at = ids.index(current.requirement.id) if current and current.requirement.id in ids else -1
        decided = Counter(r.verdict.value for r in rows if r.decided)
        guide = store.guide(document_id)
        asks = current.requirement if current and not guide else None
        return pages.TemplateResponse(
            request,
            "review.html",
            {
                "document": store.document(document_id),
                "guide": guide,
                "source": traced(asks) if asks else None,  # the Guide page a form question cites
                "earlier": earlier_decision(guide, current.requirement) if current else None,
                "view": "summary" if summary else "decide",
                "rows": shown,
                "current": current,
                "previous": ids[at - 1] if at > 0 else None,
                "following": ids[at + 1] if 0 <= at < len(ids) - 1 else None,
                "filter": wanted,
                # In Decide the kinds are what the tool found; in Summary they are what she decided. The counts are of that part only.
                "chips": [("all", "All", len(mine))] + [(kind, LABELS.get(_verdict(kind)) or PENDING[kind], counts[kind]) for kind in kinds],
                "left": left,
                "standing": [(verdict.value, name, decided[verdict.value]) for verdict, name in LABELS.items()] + [("unchecked", "Not decided", left)],
                "read": sum(r.finding is not None for r in rows),
                "total": len(rows),
                "running": runs.running(document_id),
                "blocked": runs.blocked(document_id),
                "notice": predates_notice(store, rows),
                "pinned": [d.policy.number for d in PinnedPolicies(store, store.pins(document_id)).documents()],
                "verdicts": LABELS,
            },
        )

    def offered(policy: str, sentence: str) -> tuple[Citation | None, str]:
        """What she offers with a decision that differs from the tool's: a policy, a sentence, or both.

        The sentence is looked for in the policy she names, or, with none named, in the policies a search for its
        words brings up. Found, it is a citation like any other, on its page and in the page's own wording.
        Not found, her words are kept as she gave them and are said to be unproven. The decision is hers either way.
        """
        number = policy.split(" · ")[0].strip()
        named = PinnedPolicies(store, [number]).documents() if number else []
        if sentence and not named:
            match = KeywordRetriever(store).match_expression(sentence)
            near = dict.fromkeys(c.document_id for c in store.search_commitments(match, 40)) if match else ()
            named = [document for document in map(store.document, near) if document and store.is_current(document.id)]
        if found := locate(sentence, named) if sentence else None:
            return found, ""
        return None, " ".join(part for part in (number, f"“{sentence}”" if sentence else "") if part)

    @app.get("/policy-names", include_in_schema=False)
    def policy_names():
        """Every current policy as "number · title", for the box where she names one."""
        return {"names": remembered("policy names", lambda: [f"{d.policy.number} · {d.policy.title}" for d in library.current()])}

    @app.post("/reviews/{document_id}/run")
    def run(document_id: str):
        runs.start(document_id)
        return RedirectResponse(f"/reviews/{document_id}", 303)

    @app.post("/reviews/{document_id}/rows/{requirement_id}/decision")
    def decide(
        document_id: str,
        requirement_id: str,
        verdict: Verdict = Form(),
        note: str = Form(""),
        filter: str = Form("all"),
        view: str = Form("decide"),
        policy: str = Form(""),
        quote: str = Form(""),
    ):
        """Record her decision, with any evidence she offers, then show what comes next: the next row to decide, or the summary once none is left."""
        evidence, cited = offered(policy.strip(), " ".join(quote.split()))
        store.record_decision(Decision(requirement_id, verdict, note.strip(), datetime.now(UTC), evidence, cited))
        here = f"/reviews/{document_id}"
        if view == "summary":  # a decision changed in the summary stays in view
            return RedirectResponse(f"{here}?row={requirement_id}", 303)
        rows = rows_of(document_id)
        at = next(i for i, r in enumerate(rows) if r.requirement.id == requirement_id)
        undecided = [r for r in rows[at + 1 :] + rows[:at] if not r.decided]
        if not undecided:
            return RedirectResponse(f"{here}?view=summary", 303)
        alike = next((r for r in undecided if r.key == filter), None)  # she was working through one kind: stay in it while it lasts
        following = alike or undecided[0]
        return RedirectResponse(f"{here}?filter={filter if alike else 'all'}&row={following.requirement.id}", 303)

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
        return pages.TemplateResponse(
            request,
            "page.html",
            {
                "document": document,
                "number": number,
                "parts": split_at(text, quote),
                "has_file": file_of(data, document) is not None,
            },
        )

    @app.get("/documents/{document_id}/pages")
    def whole(request: Request, document_id: str, quote: str = "", page: int = 0):
        """A whole document, page after page, as extracted. A sentence asked for is marked where it stands."""
        document = store.document(document_id)
        if document is None:
            raise HTTPException(404, "no such document")
        sheets, marked = [], 0
        for number, text in enumerate(document.pages, start=1):
            # The page's own wording of the sentence, line breaks and all, so it can be marked exactly.
            found = find_ignoring_layout(quote, text) if quote and not marked and page in (0, number) else None
            marked = number if found else marked
            sheets.append((number, split_at(text, found or "")))
        return pages.TemplateResponse(request, "document.html", {"document": document, "sheets": sheets, "marked": marked, "has_file": file_of(data, document) is not None})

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
        return pages.TemplateResponse(
            request,
            "export.html",
            {
                "document": store.document(document_id),
                "total": len(rows),
                "decided": sum(r.decided for r in rows),
                "gaps": sum(r.decided and r.verdict is not Verdict.MET for r in rows),
                "todo": to_do(store, rows),
            },
        )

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


def refuse(reason: str) -> RedirectResponse:
    """Back to the home page, with the reason shown where the file was dropped."""
    return RedirectResponse(f"/?refused={url_quote(reason)}", 303)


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


def action_of(store: Store, row: Row) -> tuple[str, str]:
    """What a decided row asks of the policy owners, and of which policy: ("update", "GG.1503").

    Not found is something to write; partly found, something to update in the policy that gave the
    evidence; a conflict, something to fix in the policy that contradicts. Nothing for an undecided row.
    """
    if not row.decided or row.verdict is Verdict.MET:
        return "", ""
    action = ACTIONS[row.verdict]
    claims = row.finding.claims if row.finding and action != "write" else ()
    cited = Counter(c.document_id for claim in claims for c in ((claim.conflict or claim.evidence) if action == "fix" else claim.evidence,) if c)
    document = store.document(cited.most_common(1)[0][0]) if cited else None
    return action, (document.policy.number if document and document.policy else "")


def to_do(store: Store, rows: list[Row]) -> list[tuple[str, str, int]]:
    """The flag list summed up: (action, policy, how many rows), updates first, then fixes, then what to write."""
    counts = Counter(action_of(store, row) for row in rows)
    order = {"update": 0, "fix": 1, "write": 2}
    return sorted(((action, policy, count) for (action, policy), count in counts.items() if action), key=lambda item: (order[item[0]], -item[2], item[1]))


def gap_list(store: Store, rows: list[Row]) -> str:
    """Every decided row that is not fully evidenced, one line per claim. Undecided rows are listed as such."""
    out = io.StringIO()
    sheet = csv.writer(out)
    sheet.writerow(["question", "requirement", "decided", "verdict", "action", "policy", "claim", "claim state", "source", "quote", "note"])
    for row in rows:
        if row.decided and row.verdict is Verdict.MET:
            continue
        note = row.decisions[-1].note if row.decided else ""
        head = [row.requirement.label, row.requirement.text, "yes" if row.decided else "no", row.status, *action_of(store, row)]
        for claim in row.finding.claims if row.finding else ():
            proof = claim.evidence or claim.conflict
            state = "found" if claim.evidence else "conflict" if claim.conflict else "not found"
            sheet.writerow([*head, claim.text, state, cite(store, proof) if proof else "", proof.quote if proof else "", note])
        if not row.finding:
            sheet.writerow([*head, "", "", "", "", note])
    return out.getvalue()
