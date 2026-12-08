"""Commands that read a regulator's document and check it: form, check, stats, guide, guide-tags."""

from __future__ import annotations

import argparse
import csv
import os
import time
from collections import Counter
from pathlib import Path

from readily import wiring
from readily.cli.common import add_extras, add_pin, comma_list, progress, progress_done
from readily.config import EVAL, SETTINGS
from readily.core.guides import Arrival, Shelf
from readily.core.ingest import PdfLoader, Sectioner
from readily.core.review import ComplianceReview, assess_all
from readily.core.search import PinnedPolicies
from readily.core.sources import NOT_READ, TABLE, UNVERIFIED, GuideExtractor, QuestionnaireParser, form_questions
from readily.core.tags import guide_sentences
from readily.core.verify import QuoteVerifier
from readily.domain import Finding, Requirement
from readily.infra.store import Store
from readily.measure.stats import Runs, changes, render, summarise


def register(commands) -> None:
    parser = commands.add_parser("form", help="list the questions in a Submission Review Form")
    parser.add_argument("pdf", type=Path)
    parser.set_defaults(handler=form)

    parser = commands.add_parser("check", help="answer a form's questions from the policies (uses the model)")
    parser.add_argument("pdf", type=Path)
    parser.add_argument("--only", type=comma_list, default=[], metavar="LABELS", help="comma-separated question labels, such as Q10,Q31")
    add_pin(parser)
    add_extras(parser)
    parser.set_defaults(handler=check)

    parser = commands.add_parser("stats", help="run a form and print its numbers; no answer key needed")
    parser.add_argument("pdf", type=Path)
    add_pin(parser)
    add_extras(parser)
    parser.add_argument("--fresh", action="store_true", help="assess every question again, not only the missing ones")
    parser.add_argument("--note", default="", help="a few words on what changed since the last run")
    parser.set_defaults(handler=stats)

    parser = commands.add_parser("guide", help="list the obligations in a policy guide (uses the model)")
    parser.add_argument("pdf", type=Path)
    parser.add_argument("--workers", type=int, default=4, help="passages read at once")
    parser.set_defaults(handler=guide)

    parser = commands.add_parser("guide-tags", help="rate every sentence of a policy guide as an obligation, on whom, and how firm")
    parser.add_argument("pdf", type=Path)
    parser.set_defaults(handler=guide_tags)


def form(args: argparse.Namespace, store: Store) -> None:
    for requirement in form_questions(args.pdf):
        print(f"{requirement.label:>4}  p{requirement.source.page:<2}  {requirement.text[:110]}")


def check(args: argparse.Namespace, store: Store) -> None:
    """Answer a form's questions, printing each as it is ready. A question that fails is named and does not stop the rest."""
    document = PdfLoader().load(args.pdf)
    extraction = QuestionnaireParser().requirements(document)
    store.save_document(document)
    store.save_extraction(document.id, extraction)
    pinned = PinnedPolicies(store, args.pin)
    for number in pinned.missing():
        print(f"not in the library, so not pinned: {number}")
    if passages := pinned.passages():
        print(f"reading in full: {', '.join(d.policy.number for d in pinned.documents())} ({len(passages)} passages)")

    review = ComplianceReview(QuestionnaireParser(), wiring.assessor(store, args.pin, args.parts), store, wiring.library(store))
    wanted = [r for r in extraction.requirements if not args.only or r.label in args.only]
    for result in assess_all(review.finding_for, wanted):
        if result.finding:
            _print_finding(store, result.requirement, result.finding)
        else:
            print(f"\n{result.requirement.label}  COULD NOT ASSESS  {result.error}")


def _print_finding(store: Store, requirement: Requirement, finding: Finding) -> None:
    def quoted(citation) -> str:
        return f'{store.policy_number(citation.document_id)} p{citation.page}: "{" ".join(citation.quote.split())[:200]}"'

    print(f"\n{requirement.label}  {finding.verdict.value.upper()}  {requirement.text[:120]}")
    for claim in finding.claims:
        print(f"   + {claim.text}\n       {quoted(claim.evidence)}" if claim.evidence else f"   - {claim.text}\n       no evidence")
        if claim.conflict:
            print(f"       ! conflict, {quoted(claim.conflict)}")
    for question in finding.term_questions:
        print(f"   ? {question}")


def stats(args: argparse.Namespace, store: Store) -> None:
    """Assess whatever is missing, then print the numbers for the whole form and what changed since last time.

    Findings are saved in the same database the web pages read, so the run also appears there as a review.
    """
    document = PdfLoader().load(args.pdf)
    extraction = QuestionnaireParser().requirements(document)
    store.save_document(document)
    store.save_extraction(document.id, extraction)
    library, pinned = wiring.library(store), PinnedPolicies(store, args.pin)
    if args.pin:
        store.save_pins(document.id, [d.policy.number for d in pinned.documents()])

    questions = extraction.requirements
    findings = {r.label: (store.finding(r.id) or (None,))[0] for r in questions}
    todo = [r for r in questions if args.fresh or findings[r.label] is None]
    failures, pace = [], ""
    if todo and not os.environ.get("ANTHROPIC_API_KEY"):
        print(f"{len(todo)} questions are not assessed yet, and no model key is set. Add ANTHROPIC_API_KEY to .env.\n")
    elif todo:
        assessor, started = wiring.assessor(store, args.pin, args.parts), time.monotonic()
        for done, result in enumerate(assess_all(assessor.assess, todo, SETTINGS.review_workers), start=1):
            progress(f"assessed {done} of {len(todo)}")
            findings[result.requirement.label] = result.finding
            if result.finding:
                store.save_finding(result.finding, library.state())
            else:
                failures.append(f"{result.requirement.label}: {result.error}")
        progress_done()
        pace = f" · {(time.monotonic() - started) / len(todo):.0f} s a question"

    runs = Runs(EVAL / "stats")
    before = runs.last()
    verdicts = {question: finding.verdict if finding else None for question, finding in findings.items()}
    summary = summarise(findings, QuoteVerifier(store.document), store.policy_number)
    reading = "reading " + ", ".join(d.policy.number for d in pinned.documents()) + " in full" if args.pin else "no policy pinned"
    print(render(summary, f"{document.name} · {reading}{pace}", changes(verdicts, before[0]) if before else None, before[1] if before else ""))
    for failure in failures:
        print(f"could not assess {failure}")
    runs.save(verdicts, args.note)


def guide(args: argparse.Namespace, store: Store) -> None:
    document, shelf = PdfLoader().load(args.pdf), Shelf(store)
    arrival, match = shelf.arrival(document)
    if arrival is not Arrival.HELD:  # on the shelf, so the web pages list it under Guides and not as a review
        shelf.add(document)
    if arrival is Arrival.LOOKS_LIKE:
        print(f"this looks like a newer edition of {match.title} ({match.edition}); both are kept. Upload it on the Guides page to replace that one.")
    extraction = GuideExtractor(wiring.writer(), Sectioner(), QuoteVerifier(store.document), args.workers).requirements(document)
    store.save_extraction(document.id, extraction)

    found = extraction.requirements
    empty = Counter("not read" if s.none_because.startswith(NOT_READ) else "flagged" if s.none_because in (TABLE, UNVERIFIED) else "none" for s in extraction.sections if not s.requirements)
    print(
        f"{len(extraction.sections)} passages: {len(found)} obligations, "
        f"{sum(r.actor == 'plan' for r in found)} on the plan; "
        f"{sum(len(s.requirements) for s in extraction.sections if s.updated)} in passages marked updated"
    )
    print(f"passages with no obligations: {dict(empty)}; unclaimed obliging sentences: {len(extraction.unclaimed)}")
    for section in extraction.sections:
        for requirement in section.requirements:
            print(f"{'*' if section.updated else ' '} p{requirement.source.page:<3} [{requirement.actor}] {requirement.text}")
    print("\nUNCLAIMED")
    for sentence in extraction.unclaimed:
        print(f"  p{sentence.page:<3} {sentence.quote[:200]}")
    print("\nNO OBLIGATIONS")
    for section in extraction.sections:
        if not section.requirements:
            print(f"  p{section.page:<3} {section.heading[:40]}: {section.none_because[:140]}")


def guide_tags(args: argparse.Namespace, store: Store) -> None:
    """Rate every sentence of a Guide with the decision model and save them for a person to read."""
    rated = guide_sentences(Sectioner().passages(PdfLoader().load(args.pdf)), wiring.decision_model())
    plan = [g for g in rated if g.is_plan_obligation]
    out = EVAL / "guide_sentences.csv"
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="") as file:
        sheet = csv.writer(file)
        sheet.writerow(["page", "obliges", "on_plan", "firm", "sentence"])
        sheet.writerows([g.where.page, f"{g.obliges:.2f}", f"{g.on_plan:.2f}", f"{g.firm:.2f}", g.where.quote] for g in rated)
    print(f"sentences {len(rated)}   obligations on the plan {len(plan)}   firm (must) {sum(g.firm >= 0.5 for g in plan)}   softer (should) {sum(g.firm < 0.5 for g in plan)}")
    print(f"every sentence with its ratings: {out}")
