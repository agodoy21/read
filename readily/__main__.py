"""Command line for the parts that need no model.

    uv run python -m readily load data/policies
    uv run python -m readily search "hospice election within 24 hours"
    uv run python -m readily form "data/forms/Regulatory Questionnaire.pdf"

And the one that does (needs ANTHROPIC_API_KEY in .env):

    uv run python -m readily check "data/forms/Regulatory Questionnaire.pdf" --only Q1,Q2,Q3

The web pages (http://127.0.0.1:8787), and an invented library to try them with:

    uv run python -m readily demo
    uv run python -m readily serve
"""

from __future__ import annotations

import argparse
import os
from collections import Counter
from pathlib import Path

from readily.assess import Assessor
from readily.ingest import POLICY_SECTIONS, PdfLoader, Sectioner
from readily.library import Library
from readily.model import ClaudeModel
from readily.review import ComplianceReview
from readily.search import Glossary, KeywordRetriever, PinnedPolicies
from readily.sources import NOT_READ, TABLE, UNVERIFIED, GuideExtractor, QuestionnaireParser
from readily.store import Store
from readily.verify import QuoteVerifier


def main() -> None:
    parser = argparse.ArgumentParser(prog="readily")
    parser.add_argument("--db", default="readily.sqlite", help="database file")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("load", help="add a folder of policies to the library").add_argument("folder", type=Path)
    commands.add_parser("search", help="search current policies").add_argument("query")
    commands.add_parser("form", help="list the questions in a Submission Review Form").add_argument("pdf", type=Path)
    check_command = commands.add_parser("check", help="answer a form's questions from the policies (uses the model)")
    check_command.add_argument("pdf", type=Path)
    check_command.add_argument("--only", help="comma-separated question labels, such as Q10,Q31")
    check_command.add_argument("--pin", help="comma-separated policy numbers to read in full for every question")
    guide_command = commands.add_parser("guide", help="list the obligations in a policy guide (uses the model)")
    guide_command.add_argument("pdf", type=Path)
    guide_command.add_argument("--workers", type=int, default=4, help="passages read at once")
    commands.add_parser("demo", help="add a small invented library and review, to try the web pages")
    serve_command = commands.add_parser("serve", help="open the web pages")
    serve_command.add_argument("--port", type=int, default=8787)
    args = parser.parse_args()

    store = Store(args.db)
    if args.command == "load":
        load(args.folder, Library(store, Sectioner(keep=POLICY_SECTIONS)))
    elif args.command == "search":
        for passage in KeywordRetriever(store).search(args.query, limit=5):
            policy = store.document(passage.document_id).policy
            print(f"\n{policy.number} p{passage.page} [{passage.section}] {policy.title}\n  {passage.text[:300]!r}")
    elif args.command == "form":
        for requirement in QuestionnaireParser().requirements(PdfLoader().load(args.pdf)).requirements:
            print(f"{requirement.label:>4}  p{requirement.source.page:<2}  {requirement.text[:110]}")
    elif args.command == "guide":
        guide(args.pdf, args.workers, store)
    elif args.command == "check":
        check(args.pdf, set(args.only.split(",")) if args.only else None, args.pin.split(",") if args.pin else [], store)
    elif args.command == "demo":
        from readily.demo import seed

        form = seed(store, Library(store, Sectioner(keep=POLICY_SECTIONS)))
        print(f"demo review ready: /reviews/{form.id}")
    elif args.command == "serve":
        import uvicorn

        from readily.api import create_app

        load_env_file(Path(".env"))
        uvicorn.run(create_app(store), host="127.0.0.1", port=args.port)


def check(pdf: Path, only: set[str] | None, pins: list[str], store: Store) -> None:
    load_env_file(Path(".env"))
    form = PdfLoader().load(pdf)
    store.save_document(form)
    library = Library(store, Sectioner(keep=POLICY_SECTIONS))
    pinned = PinnedPolicies(store, pins)
    for number in pinned.missing():
        print(f"not in the library, so not pinned: {number}")
    passages = pinned.passages()
    if passages:
        print(f"reading in full: {', '.join(d.policy.number for d in pinned.documents())} ({len(passages)} passages)")
    assessor = Assessor(
        KeywordRetriever(store), ClaudeModel(), QuoteVerifier(store.document), Glossary(store), pinned=passages
    )
    review = ComplianceReview(QuestionnaireParser(), assessor, store, library)
    for requirement, finding in review.run(form, only):
        print(f"\n{requirement.label}  {finding.verdict.value.upper()}  {requirement.text[:120]}")
        for claim in finding.claims:
            if claim.evidence:
                policy = store.document(claim.evidence.document_id).policy
                quote = " ".join(claim.evidence.quote.split())
                print(f"   + {claim.text}\n       {policy.number} p{claim.evidence.page}: \"{quote[:200]}\"")
            else:
                print(f"   - {claim.text}\n       no evidence")
            if claim.conflict:
                policy = store.document(claim.conflict.document_id).policy
                quote = " ".join(claim.conflict.quote.split())
                print(f"       ! conflict, {policy.number} p{claim.conflict.page}: \"{quote[:200]}\"")
        for question in finding.term_questions:
            print(f"   ? {question}")


def guide(pdf: Path, workers: int, store: Store) -> None:
    load_env_file(Path(".env"))
    document = PdfLoader().load(pdf)
    store.save_document(document)
    extractor = GuideExtractor(ClaudeModel(), Sectioner(), QuoteVerifier(store.document), workers)
    extraction = extractor.requirements(document)
    store.save_extraction(document.id, extraction)

    found = extraction.requirements
    empty = Counter(
        "not read" if s.none_because.startswith(NOT_READ) else "flagged" if s.none_because in (TABLE, UNVERIFIED) else "none"
        for s in extraction.sections
        if not s.requirements
    )
    print(f"{len(extraction.sections)} passages: {len(found)} obligations, "
          f"{sum(r.actor == 'plan' for r in found)} on the plan; "
          f"{sum(len(s.requirements) for s in extraction.sections if s.updated)} in passages marked updated")
    print(f"passages with no obligations: {dict(empty)}; unclaimed obliging sentences: {len(extraction.unclaimed)}")
    for section in extraction.sections:
        for requirement in section.requirements:
            mark = "*" if section.updated else " "
            print(f"{mark} p{requirement.source.page:<3} [{requirement.actor}] {requirement.text}")
    print("\nUNCLAIMED")
    for sentence in extraction.unclaimed:
        print(f"  p{sentence.page:<3} {sentence.quote[:200]}")
    print("\nNO OBLIGATIONS")
    for section in extraction.sections:
        if not section.requirements:
            print(f"  p{section.page:<3} {section.heading[:40]}: {section.none_because[:140]}")


def load_env_file(path: Path) -> None:
    """Read KEY=value lines into the environment, without overriding what is already set."""
    if path.exists():
        for line in path.read_text().splitlines():
            key, separator, value = line.partition("=")
            if separator and not key.startswith("#"):
                os.environ.setdefault(key.strip(), value.strip())


def load(folder: Path, library: Library) -> None:
    loader, outcomes, skipped = PdfLoader(), Counter(), []
    for path in sorted(folder.rglob("*.pdf")):
        document = loader.load(path)
        if document.policy is None:
            skipped.append(path.name)
        else:
            outcomes[library.add(document)] += 1
    current = library.current()
    print(", ".join(f"{count} {outcome}" for outcome, count in outcomes.items()) or "nothing added")
    print(f"{len(current)} current policies; {sum('Medi-Cal' in p.policy.programs for p in current)} apply to Medi-Cal; "
          f"{sum(not p.policy.programs for p in current)} do not state a program")
    for name in skipped:
        print(f"skipped, no policy header: {name}")


if __name__ == "__main__":
    main()
