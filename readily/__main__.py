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
import csv
import os
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

from readily import prompts
from readily.assess import Assessor
from readily.evaluate import Consistency, Evaluation, History, Judge, Labels, Outcome, Split, report, report_consistency
from readily.judge import ModelJudge
from readily.ingest import POLICY_SECTIONS, PdfLoader, Sectioner
from readily.library import Library
from readily.model import ClaudeModel
from readily.review import ComplianceReview
from readily.search import Glossary, KeywordRetriever, PinnedPolicies, likely_policies
from readily.stats import Runs, changes, render, summarise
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
    stats_command = commands.add_parser("stats", help="run a form and print its numbers; no answer key needed")
    stats_command.add_argument("pdf", type=Path)
    stats_command.add_argument("--pin", help="comma-separated policy numbers to read in full for every question")
    stats_command.add_argument("--fresh", action="store_true", help="assess every question again, not only the missing ones")
    stats_command.add_argument("--note", default="", help="a few words on what changed since the last run")
    labels_command = commands.add_parser("labels", help="write a blank answer key for a form, as CSV")
    labels_command.add_argument("pdf", type=Path)
    labels_command.add_argument("--tune", help="comma-separated questions already looked at; the rest are sealed")
    evaluate_command = commands.add_parser("evaluate", help="score the tool against an answer key (uses the model)")
    evaluate_command.add_argument("pdf", type=Path)
    evaluate_command.add_argument("labels", type=Path)
    evaluate_command.add_argument("--sealed", action="store_true", help="run the sealed set; prints totals only")
    evaluate_command.add_argument("--pin", help="comma-separated policy numbers to read in full")
    evaluate_command.add_argument("--why", default="", help="the one change this run is testing")
    evaluate_command.add_argument("--runs", type=int, default=1, help="assess the set this many times afresh and report how steady the answers are")
    evaluate_command.add_argument("--fresh", action="store_true", help="assess every question again; by default stored answers are scored")
    judge_command = commands.add_parser("judge", help="have a second reader check stored answers that have no label (uses the model)")
    judge_command.add_argument("pdf", type=Path)
    judge_command.add_argument("labels", type=Path, help="the answer key; only its split column is used")
    judge_command.add_argument("--tune", action="store_true", help="judge the tune set; the sealed set is the default")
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
    elif args.command == "stats":
        stats(args.pdf, args.pin.split(",") if args.pin else [], args.fresh, args.note, store)
    elif args.command == "labels":
        questions = QuestionnaireParser().requirements(PdfLoader().load(args.pdf)).requirements
        print(Labels.blank(questions, set(args.tune.split(",")) if args.tune else None), end="")
    elif args.command == "evaluate":
        split = Split.SEALED if args.sealed else Split.TUNE
        evaluate(args.pdf, args.labels, split, args.pin.split(",") if args.pin else [], args.why, args.fresh, args.runs, store)
    elif args.command == "judge":
        judge(args.pdf, args.labels, Split.TUNE if args.tune else Split.SEALED, store)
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


def stats(pdf: Path, pins: list[str], fresh: bool, note: str, store: Store) -> None:
    """Assess whatever is missing, then print the numbers for the whole form and what changed since last time.

    Findings are saved in the same database the web pages read, so the run also appears there as a review.
    """
    load_env_file(Path(".env"))
    form = PdfLoader().load(pdf)
    extraction = QuestionnaireParser().requirements(form)
    store.save_document(form)
    store.save_extraction(form.id, extraction)
    library = Library(store, Sectioner(keep=POLICY_SECTIONS))
    pinned = PinnedPolicies(store, pins)
    if pins:
        store.save_pins(form.id, [d.policy.number for d in pinned.documents()])

    questions = extraction.requirements
    findings = {r.label: (store.finding(r.id) or (None,))[0] for r in questions}
    todo = [r for r in questions if fresh or findings[r.label] is None]
    failures, pace = [], ""
    if todo and not os.environ.get("ANTHROPIC_API_KEY"):
        print(f"{len(todo)} questions are not assessed yet, and no model key is set. Add ANTHROPIC_API_KEY to .env.\n")
    elif todo:
        assessor = Assessor(
            KeywordRetriever(store), ClaudeModel(), QuoteVerifier(store.document), Glossary(store), pinned=pinned.passages()
        )
        started = time.monotonic()
        for done, requirement in enumerate(todo, start=1):
            print(f"\rassessing {done} of {len(todo)}", end="", file=sys.stderr, flush=True)
            try:
                findings[requirement.label] = assessor.assess(requirement)
                store.save_finding(findings[requirement.label], library.state())
            except Exception as error:  # one failed question must not stop the run
                findings[requirement.label] = None
                failures.append(f"{requirement.label}: {error}")
        print(file=sys.stderr)
        pace = f" · {(time.monotonic() - started) / len(todo):.0f} s a question"

    runs = Runs(Path("data/eval/stats"))
    before = runs.last()
    verdicts = {question: finding.verdict if finding else None for question, finding in findings.items()}
    summary = summarise(findings, QuoteVerifier(store.document), lambda document_id: store.document(document_id).policy.number)
    reading = "reading " + ", ".join(d.policy.number for d in pinned.documents()) + " in full" if pins else "no policy pinned"
    print(render(summary, f"{form.name} · {reading}{pace}", changes(verdicts, before[0]) if before else None, before[1] if before else ""))
    for failure in failures:
        print(f"could not assess {failure}")
    runs.save(verdicts, note)


def evaluate(pdf: Path, key: Path, split: Split, pins: list[str], why: str, fresh: bool, runs: int, store: Store) -> None:
    """Score one set of labelled questions against the key. Stored answers are used; missing ones are assessed."""
    load_env_file(Path(".env"))
    labels = Labels.read(key)
    questions = QuestionnaireParser().requirements(PdfLoader().load(pdf)).requirements
    pinned = PinnedPolicies(store, pins)
    model = ClaudeModel()
    assessor = Assessor(
        KeywordRetriever(store), model, QuoteVerifier(store.document), Glossary(store), pinned=pinned.passages()
    )

    def answer(requirement):
        stored = None if fresh or runs > 1 else store.finding(requirement.id)
        return stored[0] if stored else assessor.assess(requirement)

    history = History(Path("data/eval"), {
        "commit": current_commit(),
        "prompts": prompts.VERSION,
        "model": model.name,
        "pinned": " ".join(d.policy.number for d in pinned.documents()),
    })
    before = history.last(split)
    judge = Judge(lambda document_id: getattr(getattr(store.document(document_id), "policy", None), "number", None))
    evaluation = Evaluation(answer, judge, history)
    if runs > 1:  # the same set, several times, nothing changed: how steady are the answers?
        scores = [evaluation.run(questions, labels, split, f"{why} · run {n} of {runs}".strip(" ·")) for n in range(1, runs + 1)]
        print(report_consistency(split, Consistency(tuple(scores))))
        return
    score = evaluation.run(questions, labels, split, why)
    print(report(split, score, before, history.looks(split), len(labels.unlabelled)))


def judge(pdf: Path, key: Path, split: Split, store: Store) -> None:
    """A second reader checks each stored answer in a set against the whole text of the policies it relies on."""
    load_env_file(Path(".env"))
    questions = QuestionnaireParser().requirements(PdfLoader().load(pdf)).requirements
    wanted = {row["question"] for row in csv.DictReader(key.open(newline="", encoding="utf-8-sig")) if row["split"] == split}
    # The judge always reads the policy most questions point at, plus any other policy an answer quotes.
    votes = likely_policies((r.text for r in questions), KeywordRetriever(store))
    main = [document_id for document_id, _ in votes.most_common(1)]

    def read(finding):
        return [p for document_id in dict.fromkeys([*main, *finding.cited_documents]) for p in store.passages_of(document_id)]

    second_reader = ModelJudge(ClaudeModel(), QuoteVerifier(store.document), read)
    rows, counts = [], dict.fromkeys(Outcome, 0)
    for requirement in (r for r in questions if r.label in wanted):
        stored = store.finding(requirement.id)
        print(f"\rjudging {requirement.label}   ", end="", file=sys.stderr, flush=True)
        try:
            opinion = second_reader.judge(requirement, stored[0]) if stored else None
        except Exception as error:
            opinion, stored = None, None
            print(f"\ncould not judge {requirement.label}: {error}", file=sys.stderr)
        outcome = Outcome(opinion.outcome) if opinion else Outcome.UNASSESSED
        counts[outcome] += 1
        missed = opinion.missed if opinion else None
        rows.append({
            "question": requirement.label,
            "tool": stored[0].verdict.value if stored else "",
            "judge": outcome.value,
            "reason": opinion.reason if opinion else "no stored answer to judge; run stats first",
            "missed_policy": store.document(missed.document_id).policy.number if missed else "",
            "missed_page": missed.page if missed else "",
            "missed_quote": " ".join(missed.quote.split()) if missed else "",
        })
    print(file=sys.stderr)
    out = Path("data/eval/judge")
    out.mkdir(parents=True, exist_ok=True)
    with (out / f"{split}.csv").open("w", newline="") as file:
        sheet = csv.DictWriter(file, fieldnames=list(rows[0]) if rows else ["question"])
        sheet.writeheader()
        sheet.writerows(rows)
    total = len(rows)
    print(f"second reader · {split} set · {total} questions")
    print("   ".join(f"{outcome.value.replace('_', ' ')} {count}" for outcome, count in counts.items()))
    for row in rows:
        if row["judge"] != Outcome.AGREE:
            where = f" [{row['missed_policy']} p{row['missed_page']}]" if row["missed_policy"] else ""
            print(f"  {row['question']} ({row['tool']}) {row['judge'].replace('_', ' ')}{where}: {row['reason']}")
    print(f"every row, with reasons: {out / f'{split}.csv'}")


def current_commit() -> str:
    found = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, check=False)
    return found.stdout.strip() or "unknown"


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
