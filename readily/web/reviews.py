"""A review: the list of questionnaires, starting one, what to read in full, the rows, a decision, and the export.

A Guide checked against the policies is the same pages, with its obligations on the plan as rows.
"""

from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote as url_quote

from fastapi import APIRouter, Form, Request, UploadFile
from fastapi.responses import RedirectResponse, Response

from readily.core.answers import LABELS
from readily.core.gaps import gap_list, predates_notice, to_do
from readily.core.guides import source_of
from readily.core.ingest import PdfLoader
from readily.core.leads import leads_for
from readily.core.screen import FormScreen, Refused
from readily.core.search import Glossary, KeywordRetriever, PinnedPolicies, likely_policies
from readily.core.sources import Extraction, QuestionnaireParser
from readily.core.summary import differs, rests_on_her_word, summarise
from readily.core.verify import locate
from readily.domain import Citation, Decision, Document, Guide, PolicyHeader, Requirement, Verdict
from readily.web.guides import scopes_of
from readily.web.runs import PENDING, Row
from readily.web.services import At, Services

router = APIRouter()
SCREEN = FormScreen(PdfLoader(), QuestionnaireParser())
VIEWS = ("decide", "summary")  # a review has two parts that are never mixed: the rows still to decide, and what she decided
# The two lists a summary points at, beside her decisions by verdict: what to look at again, and what to complete.
SECOND_LOOKS = {"changed": ("Differs from the tool", differs), "word": ("No sentence on file", rests_on_her_word)}
NO_POLICIES = "Add your policies first. A form is checked against them."
SECONDS_A_QUESTION = 15  # measured on the real form, 8 Dec 2026: 64 questions, four at a time, about 4 minutes


def questionnaires(at: Services) -> list[tuple[Document, int, int, int]]:
    """Every questionnaire with its (questions, checked, decided), newest first. Two queries, however many there are."""

    def count() -> list[tuple[Document, int, int, int]]:
        found, decided = at.store.found(), at.store.decided()
        listed = []
        for form in at.store.reviews():
            ids = [question.id for question in at.store.extraction(form.id, Extraction).requirements]
            listed.append((form, len(ids), sum(i in found or i in decided for i in ids), sum(i in decided for i in ids)))
        return listed

    return at.remembered("questionnaires", count)


def minutes_for(at: Services, rows: int) -> int:
    return max(1, round(rows * SECONDS_A_QUESTION / at.workers / 60))


def scopes(at: Services, document_id: str) -> list[tuple[str, str, frozenset[str]]]:
    """The parts of a Guide she can choose to check, each as the ids of its rows not yet assessed."""
    waiting = {r.requirement.id for r in at.rows_of(document_id) if r.finding is None}
    return scopes_of(at.shelf, at.store.guide(document_id), at.store.extraction(document_id, Extraction), waiting)


def traced(at: Services, requirement: Requirement) -> tuple[Guide, int, list[Row]] | None:
    """The Guide page a form question cites, and what was read from it and decided there."""
    cited = source_of(requirement, at.shelf.current())
    if cited is None:
        return None
    extraction = at.store.extraction(cited.document_id, Extraction)
    read = [r for r in extraction.requirements if r.source.page == cited.page and r.actor == "plan"] if extraction else []
    return at.store.guide(cited.document_id), cited.page, [at.row_of(r) for r in read]


def found_before(at: Services, rows: list[Row]) -> list[tuple[PolicyHeader, str]]:
    """Policies that already gave evidence for the Guide pages these questions cite."""
    cited: Counter[str] = Counter()
    names: dict[str, str] = {}
    for row in rows:
        source = traced(at, row.requirement)
        for obligation in source[2] if source else ():
            for document_id in obligation.finding.cited_documents if obligation.finding else ():
                cited[document_id] += 1
                names[document_id] = source[0].short_name
    policies = [(at.store.document(d), names[d]) for d, _ in cited.most_common(3)]
    return [(d.policy, f"evidence found here while checking {name}") for d, name in policies if d and d.policy]


def earlier_decision(at: Services, guide: Guide | None, requirement: Requirement) -> tuple[str, Verdict] | None:
    """What she decided for the same sentence in the edition this Guide replaced."""
    before = at.shelf.earlier(guide, requirement) if guide and guide.replaces else None
    decisions = at.store.decisions(before.id) if before else []
    return (at.store.guide(guide.replaces).edition, decisions[-1].verdict) if decisions else None


def offered(at: Services, policy: str, sentence: str) -> tuple[Citation | None, str]:
    """What she offers with a decision that differs from the tool's: a policy, a sentence, or both.

    The sentence is looked for in the policy she names, or, with none named, in the policies a search for its
    words brings up. Found, it is a citation like any other, on its page and in the page's own wording.
    Not found, her words are kept as she gave them and are said to be unproven. The decision is hers either way.
    """
    store = at.store
    number = policy.split(" · ")[0].strip()
    named = PinnedPolicies(store, [number]).documents() if number else []
    if sentence and not named:
        match = KeywordRetriever(store).match_expression(sentence)
        near = dict.fromkeys(c.document_id for c in store.search_commitments(match, 40)) if match else ()
        named = [document for document in map(store.document, near) if document and store.is_current(document.id)]
    if found := locate(sentence, named) if sentence else None:
        return found, ""
    return None, " ".join(part for part in (number, f"“{sentence}”" if sentence else "") if part)


def refuse(reason: str) -> RedirectResponse:
    """Back to the home page, with the reason shown where the file was dropped."""
    return RedirectResponse(f"/?refused={url_quote(reason)}", 303)


@router.get("/reviews")
def reviews_page(request: Request, at: At):
    """Every questionnaire on file and how far each has got."""
    return at.render(request, "reviews.html", {"rows": questionnaires(at)})


@router.post("/reviews")
def new_review(at: At, file: UploadFile):
    """Screen the upload; keep it only if it is a form. Nothing is written for a refused file."""
    name, body = Path(file.filename or "upload.pdf").name, file.file.read(SCREEN.largest + 1)
    if not at.library.current():
        return refuse(NO_POLICIES)
    try:
        accepted = SCREEN.screen(name, body)
    except Refused as refusal:
        return refuse(f"{name}: {refusal}")
    document = accepted.document
    if at.store.extraction(document.id, Extraction) is None:  # the same file again opens its review as it stands
        (at.data / "forms").mkdir(parents=True, exist_ok=True)
        (at.data / "forms" / name).write_bytes(body)
        at.store.save_document(document)
        at.store.save_extraction(document.id, accepted.extraction)
    return RedirectResponse(f"/reviews/{document.id}/pins", 303)  # she sees what was read before anything runs


@router.get("/reviews/{document_id}/pins")
def pins_page(request: Request, at: At, document_id: str, note: str = ""):
    store, rows = at.store, at.rows_of(document_id)
    guide = store.guide(document_id)
    votes = likely_policies((r.requirement.text for r in rows), KeywordRetriever(store))
    suggestions = [(store.document(d).policy, f"{count} of {len(rows)} turn up here", count) for d, count in votes.most_common(3)]
    # What she found while checking the Guide this form cites comes first: she searched once already.
    known = {policy.number for policy, _, _ in suggestions}
    suggestions = [(policy, why, 0) for policy, why in found_before(at, rows) if policy.number not in known] + suggestions
    started = any(r.finding for r in rows) or bool(store.pins(document_id))
    # Before she has chosen, tick the policy most questions point at, if at least half do.
    lead = [policy.number for policy, _, count in suggestions if count * 2 >= len(rows)][:1]
    pinned = store.pins(document_id) if started else lead
    waiting = sum(r.finding is None for r in rows)
    return at.render(
        request,
        "pins.html",
        {
            "document": store.document(document_id),
            "note": note,
            "no_key": at.no_key(),
            "first": [r.requirement for r in rows[:3]],  # enough for her to see it is her form
            "minutes": minutes_for(at, waiting),
            "suggestions": suggestions,
            "pinned": pinned,
            "extra": ", ".join(n for n in pinned if n not in {policy.number for policy, _, _ in suggestions}),
            "guide": guide,
            "scopes": [(key, name, len(ids), minutes_for(at, len(ids))) for key, name, ids in scopes(at, document_id)] if guide else [],
            "total": len(rows),
            "started": started,
        },
    )


@router.post("/reviews/{document_id}/pins")
def save_pins(at: At, document_id: str, numbers: list[str] = Form([]), more: str = Form(""), scope: str = Form("")):
    wanted = [*numbers, *(n.strip() for n in more.split(",") if n.strip())]
    missing = PinnedPolicies(at.store, wanted).missing()
    if missing:
        note = url_quote(f"Not in the library: {', '.join(missing)}. Nothing was changed.")
        return RedirectResponse(f"/reviews/{document_id}/pins?note={note}", 303)
    at.store.save_pins(document_id, dict.fromkeys(wanted))
    chosen = {key: ids for key, _, ids in scopes(at, document_id)} if at.store.guide(document_id) else {}
    at.runs.start(document_id, only=chosen.get(scope))  # a Guide runs the part she chose; a form runs whole
    return RedirectResponse(f"/reviews/{document_id}", 303)


@router.get("/reviews/{document_id}")
def review_page(request: Request, at: At, document_id: str, view: str = "", filter: str = "all", row: str = ""):
    """One review, in two parts: Decide holds the rows she has not decided, Summary the ones she has.

    A row asked for by its id opens in the part it belongs to, so a link to a row never has to know which.
    """
    store, rows = at.store, at.rows_of(document_id)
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
    names = {verdict.value: name for verdict, name in LABELS.items()} | PENDING
    report = summary and picked is None  # the summary itself; one decided row, opened from it, is the row page
    wanted = filter if filter in kinds or (report and filter in SECOND_LOOKS) else "all"
    shown = [r for r in mine if SECOND_LOOKS[wanted][1](r)] if wanted in SECOND_LOOKS else [r for r in mine if wanted in ("all", r.key)]
    current = picked or (shown[0] if shown and not report else None)
    ids = [r.requirement.id for r in shown]
    at_row = ids.index(current.requirement.id) if current and current.requirement.id in ids else -1
    decided = Counter(r.verdict.value for r in rows if r.decided)
    guide = store.guide(document_id)
    asks = current.requirement if current and not guide else None
    return at.render(
        request,
        "review.html",
        {
            "document": store.document(document_id),
            "guide": guide,
            "source": traced(at, asks) if asks else None,  # the Guide page a form question cites
            "earlier": earlier_decision(at, guide, current.requirement) if current else None,
            "leads": leads_for(current.requirement, current.finding, store) if current and current.finding else [],  # where to look by hand
            "view": "summary" if summary else "decide",
            "report": summarise(store, rows) if report and left < len(rows) else None,
            "second_looks": [(key, name) for key, (name, _) in SECOND_LOOKS.items()],
            "rows": shown,
            "current": current,
            "previous": ids[at_row - 1] if at_row > 0 else None,
            "following": ids[at_row + 1] if 0 <= at_row < len(ids) - 1 else None,
            "filter": wanted,
            # In Decide the kinds are what the tool found; in Summary they are what she decided. The counts are of that part only.
            "chips": [("all", "All", len(mine))] + [(kind, names[kind], counts[kind]) for kind in kinds],
            "left": left,
            "standing": [(verdict.value, name, decided[verdict.value]) for verdict, name in LABELS.items()] + [("unchecked", "Not decided", left)],
            "read": sum(r.finding is not None for r in rows),
            "total": len(rows),
            "running": at.runs.running(document_id),
            "blocked": at.runs.blocked(document_id),
            "notice": predates_notice(store, rows),
            "pinned": [d.policy.number for d in PinnedPolicies(store, store.pins(document_id)).documents()],
            "verdicts": LABELS,
        },
    )


@router.post("/reviews/{document_id}/run")
def run(at: At, document_id: str):
    at.runs.start(document_id)
    return RedirectResponse(f"/reviews/{document_id}", 303)


@router.post("/reviews/{document_id}/rows/{requirement_id}/decision")
def decide(
    at: At,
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
    evidence, cited = offered(at, policy.strip(), " ".join(quote.split()))
    at.store.record_decision(Decision(requirement_id, verdict, note.strip(), datetime.now(UTC), evidence, cited))
    here = f"/reviews/{document_id}"
    if view == "summary":  # a decision changed in the summary stays in view
        return RedirectResponse(f"{here}?row={requirement_id}", 303)
    rows = at.rows_of(document_id)
    index = next(i for i, r in enumerate(rows) if r.requirement.id == requirement_id)
    undecided = [r for r in rows[index + 1 :] + rows[:index] if not r.decided]
    if not undecided:
        return RedirectResponse(f"{here}?view=summary", 303)
    alike = next((r for r in undecided if r.key == filter), None)  # she was working through one kind: stay in it while it lasts
    following = alike or undecided[0]
    return RedirectResponse(f"{here}?filter={filter if alike else 'all'}&row={following.requirement.id}", 303)


@router.post("/terms")
def confirm_term(at: At, term: str = Form(), equivalent: str = Form(), back: str = Form("/")):
    if term.strip() and equivalent.strip():
        Glossary(at.store).confirm(term.strip(), equivalent.strip())
    return RedirectResponse(back, 303)


@router.get("/reviews/{document_id}/export")
def export_page(request: Request, at: At, document_id: str):
    rows = at.rows_of(document_id)
    return at.render(
        request,
        "export.html",
        {
            "document": at.store.document(document_id),
            "total": len(rows),
            "decided": sum(r.decided for r in rows),
            "gaps": sum(r.decided and r.verdict is not Verdict.MET for r in rows),
            "todo": to_do(at.store, rows),
        },
    )


@router.get("/reviews/{document_id}/export.csv")
def export_csv(at: At, document_id: str):
    return Response(gap_list(at.store, at.rows_of(document_id)), media_type="text/csv", headers={"Content-Disposition": 'attachment; filename="gap-list.csv"'})
