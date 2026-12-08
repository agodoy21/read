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
import json
import os
import random
import subprocess
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

from readily import prompts, wiring
from readily.config import SETTINGS
from readily.core.decide import STATES, ClaimScorer, fit
from readily.core.guides import Arrival, Shelf
from readily.core.ingest import POLICY_SECTIONS, PdfLoader, Sectioner, sentences
from readily.core.library import Library
from readily.core.review import ComplianceReview
from readily.core.search import KeywordRetriever, PinnedPolicies, likely_policies
from readily.core.sources import NOT_READ, TABLE, UNVERIFIED, GuideExtractor, QuestionnaireParser
from readily.core.tags import SentenceTagger, guide_sentences
from readily.core.verify import QuoteVerifier
from readily.infra.store import Store
from readily.measure.evaluate import Consistency, Evaluation, History, Judge, Labels, Outcome, Score, Split, report, report_consistency
from readily.measure.judge import DecisionJudge, ModelJudge
from readily.measure.stats import Runs, changes, render, summarise
from readily.measure.trial import Setup, Trial, Trials, compare, listing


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
    check_command.add_argument("--decide", nargs="?", const=",".join(wiring.PARTS), default="", help="use the decision model: any of rank, second, conflict; all three when given alone")
    guide_command = commands.add_parser("guide", help="list the obligations in a policy guide (uses the model)")
    guide_command.add_argument("pdf", type=Path)
    guide_command.add_argument("--workers", type=int, default=4, help="passages read at once")
    stats_command = commands.add_parser("stats", help="run a form and print its numbers; no answer key needed")
    stats_command.add_argument("pdf", type=Path)
    stats_command.add_argument("--pin", help="comma-separated policy numbers to read in full for every question")
    stats_command.add_argument("--decide", nargs="?", const=",".join(wiring.PARTS), default="", help="use the decision model: any of rank, second, conflict; all three when given alone")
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
    evaluate_command.add_argument("--decide", nargs="?", const=",".join(wiring.PARTS), default="", help="use the decision model: any of rank, second, conflict; all three when given alone")
    evaluate_command.add_argument("--runs", type=int, default=1, help="assess the set this many times afresh and report how steady the answers are")
    evaluate_command.add_argument("--fresh", action="store_true", help="assess every question again; by default stored answers are scored")
    trial_command = commands.add_parser("trial", help="measure a set-up of the tool over a whole form, and keep each run")
    actions = trial_command.add_subparsers(dest="action", required=True)
    run_action = actions.add_parser("run", help="run a set-up and keep the result under data/trials/<name>/<run>")
    run_action.add_argument("name", help="a short name for this set-up, such as baseline or pinned")
    run_action.add_argument("--pin", help="comma-separated policy numbers to read in full for every question")
    run_action.add_argument("--decide", nargs="?", const=",".join(wiring.PARTS), default="", help="use the decision model: any of rank, second, conflict; all three when given alone")
    run_action.add_argument("--note", default="", help="a few words on what this set-up is testing")
    rerun_action = actions.add_parser("rerun", help="run stored set-ups again with the code as it is now, and show what changed")
    rerun_action.add_argument("names", nargs="*", help="the set-ups to run again")
    rerun_action.add_argument("--all", action="store_true", help="every set-up on file")
    for action in (run_action, rerun_action):
        action.add_argument("--workers", type=int, default=4, help="questions assessed at once")
        action.add_argument("--form", type=Path, help="the form; found by itself when data/forms holds one PDF")
        action.add_argument("--labels", type=Path, help="the answer key; data/labels/hospice.csv unless named")
    actions.add_parser("list", help="every set-up with its latest numbers and where it is kept")
    actions.add_parser("show", help="one run's report and folder").add_argument("trial", help="name, or name@run")
    compare_action = actions.add_parser("compare", help="two runs side by side: what was fixed, what broke, which answers changed")
    compare_action.add_argument("before", help="name, or name@run")
    compare_action.add_argument("after", help="name, or name@run")
    calibrate_command = commands.add_parser("calibrate", help="rate the sentences the answer key accepts against random ones, and set the cut-offs (uses the model)")
    calibrate_command.add_argument("pdf", type=Path)
    calibrate_command.add_argument("labels", type=Path)
    judge_command = commands.add_parser("judge", help="have a second reader check stored answers that have no label (uses the model)")
    judge_command.add_argument("pdf", type=Path)
    judge_command.add_argument("labels", type=Path, help="the answer key; only its split column is used")
    judge_command.add_argument("--tune", action="store_true", help="judge the tune set; the sealed set is the default")
    judge_command.add_argument("--decide", action="store_true", help="judge with the decision model, a different kind of reader from the one being judged")
    tag_command = commands.add_parser("tag", help="tag every policy sentence once with the decision model, and report what the heading rule leaves out")
    tag_command.add_argument("--limit", type=int, default=0, help="tag only this many policies; 0 means all")
    guide_tags_command = commands.add_parser("guide-tags", help="rate every sentence of a policy guide as an obligation, on whom, and how firm")
    guide_tags_command.add_argument("pdf", type=Path)
    commands.add_parser("demo", help="add a small invented library and review, to try the web pages")
    serve_command = commands.add_parser("serve", help="open the web pages")
    serve_command.add_argument("--decide", nargs="?", const=",".join(wiring.PARTS), default="", help="use the decision model: any of rank, second, conflict; all three when given alone")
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
        check(args.pdf, set(args.only.split(",")) if args.only else None, args.pin.split(",") if args.pin else [], wiring.parts_from(args.decide), store)
    elif args.command == "stats":
        stats(args.pdf, args.pin.split(",") if args.pin else [], args.fresh, args.note, wiring.parts_from(args.decide), store)
    elif args.command == "labels":
        questions = QuestionnaireParser().requirements(PdfLoader().load(args.pdf)).requirements
        print(Labels.blank(questions, set(args.tune.split(",")) if args.tune else None), end="")
    elif args.command == "evaluate":
        split = Split.SEALED if args.sealed else Split.TUNE
        evaluate(args.pdf, args.labels, split, args.pin.split(",") if args.pin else [], args.why, args.fresh, args.runs, wiring.parts_from(args.decide), store)
    elif args.command == "trial":
        trial_command_line(args, store)
    elif args.command == "calibrate":
        calibrate(args.pdf, args.labels, store)
    elif args.command == "judge":
        judge(args.pdf, args.labels, Split.TUNE if args.tune else Split.SEALED, args.decide, store)
    elif args.command == "tag":
        tag(args.limit, store)
    elif args.command == "guide-tags":
        guide_tags(args.pdf, store)
    elif args.command == "demo":
        from readily.demo import seed

        form = seed(store, Library(store, Sectioner(keep=POLICY_SECTIONS)))
        print(f"demo review ready: /reviews/{form.id}")
    elif args.command == "serve":
        import uvicorn

        from readily.web.app import create_app

        load_env_file(Path(".env"))
        uvicorn.run(create_app(store, parts=wiring.parts_from(args.decide)), host="127.0.0.1", port=args.port)


def check(pdf: Path, only: set[str] | None, pins: list[str], parts: tuple[str, ...], store: Store) -> None:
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
    assessor = wiring.assessor(store, pins, parts)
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


def stats(pdf: Path, pins: list[str], fresh: bool, note: str, parts: tuple[str, ...], store: Store) -> None:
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
        assessor = wiring.assessor(store, pins, parts)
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


def evaluate(pdf: Path, key: Path, split: Split, pins: list[str], why: str, fresh: bool, runs: int, parts: tuple[str, ...], store: Store) -> None:
    """Score one set of labelled questions against the key. Stored answers are used; missing ones are assessed."""
    load_env_file(Path(".env"))
    labels = Labels.read(key)
    questions = QuestionnaireParser().requirements(PdfLoader().load(pdf)).requirements
    pinned = PinnedPolicies(store, pins)
    assessor = wiring.assessor(store, pins, parts)

    def answer(requirement):
        stored = None if fresh or runs > 1 else store.finding(requirement.id)
        return stored[0] if stored else assessor.assess(requirement)

    history = History(Path("data/eval"), {
        "commit": current_commit(),
        "prompts": prompts.VERSION,
        "model": SETTINGS.writer.name,
        "pinned": " ".join(d.policy.number for d in pinned.documents()),
        "decide": " ".join(parts),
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


def only_file(given: Path | None, folder: str, pattern: str) -> Path:
    """The file named, or the single one in a folder."""
    if given:
        return given
    found = sorted(Path(folder).glob(pattern))
    if len(found) != 1:
        raise SystemExit(f"{folder} holds {len(found)} files matching {pattern}; name the one to use")
    return found[0]


def trial_command_line(args: argparse.Namespace, store: Store) -> None:
    trials = Trials()
    if args.action == "list":
        print(listing(trials))
    elif args.action == "show":
        print(trials.load(args.trial).report)
        print(f"kept in {trials.folder(args.trial)}")
    elif args.action == "compare":
        print(compare(trials.load(args.before), trials.load(args.after)))
    elif args.action == "run":
        pins = args.pin.split(",") if args.pin else []
        run = run_trial(args.name, pins, wiring.parts_from(args.decide), args.note, args, store)
        print(f"\n{run.report}\n\nkept in {trials.save(run)}")
    elif args.action == "rerun":
        for name in trials.names() if args.all else args.names:
            before = trials.load(name)
            after = run_trial(name, list(before.setup.pinned), before.setup.parts, before.setup.note, args, store)
            print(f"\n{compare(before, after)}\n\nkept in {trials.save(after)}")


def run_trial(name: str, pins: list[str], parts: tuple[str, ...], note: str, args: argparse.Namespace, store: Store) -> Trial:
    """One set-up, the whole form: assess every question afresh, score the labelled ones, and have a second
    reader check the unseen ones. A review's stored answers are not touched."""
    load_env_file(Path(".env"))
    questions = QuestionnaireParser().requirements(PdfLoader().load(only_file(args.form, "data/forms", "*.pdf"))).requirements
    key = only_file(args.labels, "data/labels", "hospice.csv")
    labels = Labels.read(key)
    assessor, verifier = wiring.assessor(store, pins, parts), QuoteVerifier(store.document)
    number = lambda document_id: getattr(getattr(store.document(document_id), "policy", None), "number", None)  # noqa: E731

    done = 0

    def answer(requirement):
        nonlocal done
        try:
            return assessor.assess(requirement)
        except Exception as error:  # one failed question must not stop the trial
            print(f"\ncould not assess {requirement.label}: {error}", file=sys.stderr)
            return None
        finally:
            done += 1
            print(f"\rassessed {done} of {len(questions)}", end="", file=sys.stderr, flush=True)

    started = time.monotonic()
    with ThreadPoolExecutor(args.workers) as pool:
        answers = dict(zip((r.label for r in questions), pool.map(answer, questions), strict=True))
    minutes = (time.monotonic() - started) / 60
    print(file=sys.stderr)

    marker = Judge(number)
    outcomes = {q: marker.judge(answers.get(q), label) for q, label in labels.of(Split.TUNE).items()}

    unseen = {row["question"] for row in csv.DictReader(key.open(newline="", encoding="utf-8-sig")) if row["split"] == Split.SEALED}
    votes = likely_policies((r.text for r in questions), KeywordRetriever(store))
    main_policy = [document_id for document_id, _ in votes.most_common(1)]

    def read(finding):
        return [p for document_id in dict.fromkeys([*main_policy, *finding.cited_documents]) for p in store.passages_of(document_id)]

    decider = wiring.decision_model()
    second_reader = DecisionJudge(ClaimScorer(decider, store), verifier, read, wiring.cutoffs())
    opinions = {}
    for requirement in questions:
        if requirement.label in unseen and answers.get(requirement.label):
            print(f"\rsecond reader on {requirement.label}   ", end="", file=sys.stderr, flush=True)
            opinions[requirement.label] = second_reader.judge(requirement, answers[requirement.label])
    print(file=sys.stderr)

    cuts = wiring.cutoffs()
    setup = Setup(
        name=name, when=datetime.now(UTC).isoformat(timespec="seconds"), commit=current_commit(), prompts=prompts.VERSION,
        writer=SETTINGS.writer.name, decider=decider.name, pinned=tuple(pins), parts=parts, likely=cuts.likely, related=cuts.related, note=note,
    )
    summary = summarise(answers, verifier, number)
    reading = "reading " + ", ".join(pins) + " in full" if pins else "no policy pinned"
    using = "decision model: " + ", ".join(parts) if parts else "decision model off"
    counts = {outcome: sum(1 for o in opinions.values() if o.outcome == outcome) for outcome in (Outcome.AGREE, Outcome.TOO_GENEROUS, Outcome.TOO_STRICT)}
    text = "\n\n".join([
        render(summary, f"trial {name} · {reading} · {using} · {minutes:.0f} minutes"),
        report(Split.TUNE, Score(outcomes), None, 0),
        f"unseen · {len(opinions)} questions · second reader ({decider.name})\n"
        + "   ".join(f"{outcome.value.replace('_', ' ')} {count}" for outcome, count in counts.items()),
    ])
    return Trial(setup, answers, outcomes, opinions, text)


def calibrate(pdf: Path, key: Path, store: Store) -> None:
    """Step 0: do the sentences the answer key accepts rate higher than random ones from the same policy?

    For each labelled question, its accepted quotes and three times as many random sentences are rated
    against every claim the stored answer left unproven. A sentence keeps its best rating.
    """
    load_env_file(Path(".env"))
    questions = {r.label: r for r in QuestionnaireParser().requirements(PdfLoader().load(pdf)).requirements}
    accepted: dict[str, list[tuple[str, str]]] = {}
    for row in csv.DictReader(key.open(newline="", encoding="utf-8-sig")):
        if row["split"] == Split.TUNE and row["verdict"] in ("met", "partial") and row.get("quote"):
            accepted.setdefault(row["question"], []).append((row["policy"], row["quote"]))

    decisions, dice, rated = wiring.decision_model(), random.Random(7), []
    for done, (label, places) in enumerate(accepted.items(), start=1):
        stored = store.finding(questions[label].id)
        unproven = [claim.text for claim in stored[0].claims if not claim.evidence] if stored else []
        if not unproven:
            continue
        print(f"\rrating {done} of {len(accepted)}", end="", file=sys.stderr, flush=True)
        quotes = [quote for _, quote in places]
        pool = [
            sentence
            for number in dict.fromkeys(policy for policy, _ in places)
            for passage in store.passages_of(store.current_revision(number).id)
            for sentence in sentences(passage.text)
            if not any(sentence in quote or quote in sentence for quote in quotes)
        ]
        texts = quotes + dice.sample(pool, min(len(pool), 3 * len(quotes)))
        best = [0.0] * len(texts)
        for claim in unproven:
            best = [max(old, new) for old, new in zip(best, decisions.chances(STATES.format(claim), texts), strict=True)]
        rated += [(chance, position < len(quotes)) for position, chance in enumerate(best)]
    print(file=sys.stderr)

    def share(group: list[float], cut: float) -> str:
        return f"{sum(c >= cut for c in group) / len(group):.0%}" if group else "n/a"

    yes, no = [c for c, ok in rated if ok], [c for c, ok in rated if not ok]
    cutoffs = fit(rated)
    print(f"accepted sentences {len(yes)}: mean {sum(yes) / len(yes):.2f}, at or above 0.7: {share(yes, 0.7)}, at or above 0.35: {share(yes, 0.35)}")
    print(f"random sentences   {len(no)}: mean {sum(no) / len(no):.2f}, at or above 0.7: {share(no, 0.7)}, at or above 0.35: {share(no, 0.35)}")
    print(f"cut-offs read off these: likely {cutoffs.likely:.2f}, related {cutoffs.related:.2f}  (saved to {wiring.CUTOFFS})")
    wiring.CUTOFFS.parent.mkdir(parents=True, exist_ok=True)
    wiring.CUTOFFS.write_text(json.dumps({"likely": cutoffs.likely, "related": cutoffs.related}))


def judge(pdf: Path, key: Path, split: Split, decide: bool, store: Store) -> None:
    """A second reader checks each stored answer in a set against the whole text of the policies it relies on."""
    load_env_file(Path(".env"))
    questions = QuestionnaireParser().requirements(PdfLoader().load(pdf)).requirements
    wanted = {row["question"] for row in csv.DictReader(key.open(newline="", encoding="utf-8-sig")) if row["split"] == split}
    # The judge always reads the policy most questions point at, plus any other policy an answer quotes.
    votes = likely_policies((r.text for r in questions), KeywordRetriever(store))
    main = [document_id for document_id, _ in votes.most_common(1)]

    def read(finding):
        return [p for document_id in dict.fromkeys([*main, *finding.cited_documents]) for p in store.passages_of(document_id)]

    verifier = QuoteVerifier(store.document)
    if decide:
        second_reader = DecisionJudge(ClaimScorer(wiring.decision_model(), store), verifier, read, wiring.cutoffs())
    else:
        second_reader = ModelJudge(wiring.writer(), verifier, read)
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
    print(f"second reader ({'decision model' if decide else 'writing model'}) · {split} set · {total} questions")
    print("   ".join(f"{outcome.value.replace('_', ' ')} {count}" for outcome, count in counts.items()))
    for row in rows:
        if row["judge"] != Outcome.AGREE:
            where = f" [{row['missed_policy']} p{row['missed_page']}]" if row["missed_policy"] else ""
            print(f"  {row['question']} ({row['tool']}) {row['judge'].replace('_', ' ')}{where}: {row['reason']}")
    print(f"every row, with reasons: {out / f'{split}.csv'}")


def tag(limit: int, store: Store) -> None:
    """Tag the sentences of every current policy, then count the commitments the heading rule leaves out."""
    load_env_file(Path(".env"))
    tagger = SentenceTagger(wiring.decision_model(), store)
    policies = store.current_policies()[: limit or None]
    kept, everything = Sectioner(keep=POLICY_SECTIONS), Sectioner()
    new = hidden = 0
    for done, policy in enumerate(policies, start=1):
        print(f"\rtagging {done} of {len(policies)}", end="", file=sys.stderr, flush=True)
        searched = kept.passages(policy)
        outside = [p for p in everything.passages(policy) if p.section not in POLICY_SECTIONS]
        new += tagger.tag([*searched, *outside])
        hidden += sum(1 for p in outside for s in sentences(p.text) if (t := tagger.of(s)) and t.commits >= 0.7)
    print(file=sys.stderr)
    print(f"policies {len(policies)}   sentences newly tagged {new}   tags on file {store.tagged()}")
    print(f"outside the three searched headings, sentences rated as a plan commitment: {hidden}")


def guide_tags(pdf: Path, store: Store) -> None:
    """Rate every sentence of a Guide with the decision model and save them for a person to read."""
    load_env_file(Path(".env"))
    document = PdfLoader().load(pdf)
    rated = guide_sentences(Sectioner().passages(document), wiring.decision_model())
    plan = [g for g in rated if g.is_plan_obligation]
    out = Path("data/eval/guide_sentences.csv")
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="") as file:
        sheet = csv.writer(file)
        sheet.writerow(["page", "obliges", "on_plan", "firm", "sentence"])
        sheet.writerows([g.where.page, f"{g.obliges:.2f}", f"{g.on_plan:.2f}", f"{g.firm:.2f}", g.where.quote] for g in rated)
    print(f"sentences {len(rated)}   obligations on the plan {len(plan)}   firm (must) {sum(g.firm >= 0.5 for g in plan)}   softer (should) {sum(g.firm < 0.5 for g in plan)}")
    print(f"every sentence with its ratings: {out}")


def current_commit() -> str:
    found = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, check=False)
    return found.stdout.strip() or "unknown"


def guide(pdf: Path, workers: int, store: Store) -> None:
    load_env_file(Path(".env"))
    document = PdfLoader().load(pdf)
    shelf = Shelf(store)
    arrival, match = shelf.arrival(document)
    if arrival is not Arrival.HELD:  # on the shelf, so the web pages list it under Guides and not as a review
        shelf.add(document)
    if arrival is Arrival.LOOKS_LIKE:
        print(f"this looks like a newer edition of {match.title} ({match.edition}); both are kept. Upload it on the Guides page to replace that one.")
    extractor = GuideExtractor(wiring.writer(), Sectioner(), QuoteVerifier(store.document), workers)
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
