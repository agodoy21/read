"""The commitment pages: one policy read sentence by sentence, and a search across every policy.

A policy page shows what the file says, one sentence at a time, and what rests on each sentence:
the questionnaire answers and the Guide obligations that quote it. The search page is her Ctrl-F,
done once across the whole library.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.templating import Jinja2Templates

from readily.core.commitments import by_coverage, changed, commitments_of, quoted_by, relied_on
from readily.core.ingest import POLICY_SECTIONS, Sectioner
from readily.core.search import KeywordRetriever
from readily.core.sources import Extraction
from readily.domain import Citation, Commitment, Document
from readily.infra.store import Store
from readily.web.remembered import Remembered

KINDS = {"all": "All", "must": "Must", "may": "May", "states": "States", "measured": "Number or deadline", "relied": "Relied on"}
MOST = 100  # sentences shown for one search; she narrows the words to see others


@dataclass(frozen=True)
class Line:
    """One commitment as a page shows it."""

    commitment: Commitment
    relied: tuple[tuple[str, str], ...] = ()  # (address, name) of each answer that rests on it

    def matches(self, wanted: str, words: Sequence[str] = ()) -> bool:
        c = self.commitment
        kept = {"all": True, "measured": c.measured, "relied": bool(self.relied)}.get(wanted, c.binds.value == wanted)
        return kept and all(word in c.text.lower() for word in words)


def known_requirements(store: Store) -> dict[str, tuple[str, str]]:
    """Where every question and obligation lives: its id -> (the address of its review row, what to call it)."""
    known: dict[str, tuple[str, str]] = {}
    sources = [(form.id, form.name) for form in store.reviews()] + [(guide.document_id, guide.short_name) for guide in store.guides()]
    for document_id, name in sources:
        extraction = store.extraction(document_id, Extraction)
        for requirement in extraction.requirements if extraction else ():
            known[requirement.id] = (f"/reviews/{document_id}?filter=all&row={requirement.id}", f"{name}, {requirement.label}")
    return known


def relied_ids(store: Store) -> dict[str, set[str]]:
    """For each policy revision that is quoted as evidence, the ids of its commitments that are doing work."""
    quotes: dict[str, list[Citation]] = {}
    for finding in store.findings():
        for claim in finding.claims:
            for citation in (claim.evidence, claim.conflict):
                if citation:
                    quotes.setdefault(citation.document_id, []).append(citation)
    resting: dict[str, set[str]] = {}
    for document_id, cited in quotes.items():
        commitments = store.commitments_of(document_id)
        resting[document_id] = {c.id for citation in cited for c in quoted_by(commitments, citation)}
    return resting


def add_commitment_routes(app: FastAPI, pages: Jinja2Templates, store: Store, data: Path, file_of: Callable, remembered: Remembered) -> Callable[[], dict[str, set[str]]]:
    """Register the policy and search pages. Returns the lookup of what is relied on, for the policies list."""
    sectioner = Sectioner(keep=POLICY_SECTIONS)
    known = lambda: remembered("known requirements", lambda: known_requirements(store))  # noqa: E731
    relied = lambda: remembered("relied on", lambda: relied_ids(store))  # noqa: E731

    def lines_of(document: Document) -> list[Line]:
        commitments, rows = store.commitments_of(document.id), known()
        resting = relied_on(commitments, store.findings_citing(document.id))
        return [Line(c, tuple(dict.fromkeys(rows[f.requirement_id] for f in resting.get(c.id, ()) if f.requirement_id in rows))) for c in commitments]

    def since_last_revision(document: Document, commitments: Sequence[Commitment]) -> dict | None:
        """What this revision removed and added, by the sentence, and which answers rested on a sentence that went."""
        older = [d for d in store.revisions(document.policy.number) if d.id != document.id and d.policy.revised <= document.policy.revised]
        if not older or not store.is_current(document.id):
            return None
        previous = older[0]
        removed, added = changed(commitments_of(sectioner.passages(previous)), commitments)
        resting = relied_on(removed, store.findings_citing(previous.id))
        rows = dict.fromkeys(known()[f.requirement_id] for findings in resting.values() for f in findings if f.requirement_id in known())
        return {"previous": previous, "removed": len(removed), "added": len(added), "rows": list(rows)} if removed or added else None

    @app.get("/policies/{document_id}")
    def policy_page(request: Request, document_id: str, view: str = "commitments", kind: str = "all", q: str = "", section: str = ""):
        document = store.document(document_id)
        if document is None or document.policy is None:
            raise HTTPException(404, "no such policy")
        lines = lines_of(document)
        wanted, words = kind if kind in KINDS else "all", q.lower().split()
        kept = [line for line in lines if line.matches(wanted, words)]
        outline = {}
        for line in kept:
            outline[line.commitment.section] = outline.get(line.commitment.section, 0) + 1
        return pages.TemplateResponse(
            request,
            "policy.html",
            {
                "document": document,
                "current": store.is_current(document_id),
                "has_file": file_of(data, document) is not None,
                "view": "pages" if view == "pages" else "commitments",
                "kind": wanted,
                "q": q,
                "section": section,
                "chips": [(key, name, sum(line.matches(key) for line in lines)) for key, name in KINDS.items()],
                "shown": [line for line in kept if not section or line.commitment.section == section],
                "outline": list(outline.items()),
                # What is searched for evidence, as (section, page), in reading order: the Pages view's outline.
                "searched": list(dict.fromkeys((p.section, p.page) for p in store.passages_of(document_id))),
                "since": since_last_revision(document, [line.commitment for line in lines]),
            },
        )

    @app.get("/commitments/find", include_in_schema=False)
    def find(q: str = ""):
        """The few sentences that best match her words, for picking one as evidence. The same search as the page below."""
        match = KeywordRetriever(store).match_expression(q)
        best = [c for c in by_coverage(store.search_commitments(match, 60), q) if store.is_current(c.document_id)][:8] if match else []
        policies = {c.document_id: store.document(c.document_id).policy for c in best}
        return {"found": [{"number": policies[c.document_id].number, "title": policies[c.document_id].title, "page": c.page, "text": c.text} for c in best]}

    @app.get("/commitments")
    def search_page(request: Request, q: str = "", kind: str = "all", programs: str = "medi-cal"):
        """Find what the policies say: sentences back, most relevant first, each with its policy and page."""
        retriever, wanted = KeywordRetriever(store), kind if kind in KINDS else "all"
        match = retriever.match_expression(q)
        found = by_coverage(store.search_commitments(match, MOST * 6), q) if match else []
        if programs != "all":
            found = [c for c in found if retriever.applies(c.document_id)]
        resting = relied() if found else {}
        lines = [Line(c, (("", ""),) if c.id in resting.get(c.document_id, ()) else ()) for c in found]
        kept = [line for line in lines if line.matches(wanted)]
        counts = store.commitment_counts()
        return pages.TemplateResponse(
            request,
            "commitments.html",
            {
                "q": q,
                "kind": wanted,
                "programs": programs,
                "chips": [(key, name, sum(line.matches(key) for line in lines)) for key, name in KINDS.items()],
                "shown": [(line, store.document(line.commitment.document_id).policy) for line in kept[:MOST]],
                "found": len(kept),
                "most": MOST,
                "ceiling": len(found) >= MOST * 6,
                "total": sum(counts.values()),
                "policies": len(counts),
            },
        )

    return relied
