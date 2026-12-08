"""Commands that measure the tool: labels, evaluate, trial, calibrate, judge."""

from __future__ import annotations

import argparse
import csv
from pathlib import Path

from readily import prompts, wiring
from readily.cli.common import add_extras, add_pin, comma_list, only_file, progress, progress_done
from readily.config import ANSWER_KEY, EVAL, FORMS, SETTINGS, current_commit
from readily.core.decide import ClaimScorer
from readily.core.search import PinnedPolicies
from readily.core.sources import form_questions
from readily.core.verify import QuoteVerifier
from readily.infra.store import Store
from readily.measure.calibrate import NothingToCalibrate, calibrate
from readily.measure.evaluate import Answers, Consistency, Evaluation, History, Judge, Labels, Outcome, Split, report, report_consistency
from readily.measure.judge import DecisionJudge, ModelJudge, reading_for
from readily.measure.trial import Trials, compare, listing, run_trial


def register(commands) -> None:
    parser = commands.add_parser("labels", help="write a blank answer key for a form, as CSV")
    parser.add_argument("pdf", type=Path)
    parser.add_argument("--tune", type=comma_list, metavar="LABELS", help="comma-separated questions already looked at; the rest are sealed")
    parser.set_defaults(handler=labels)

    parser = commands.add_parser("evaluate", help="score the tool against an answer key (uses the model)")
    parser.add_argument("pdf", type=Path)
    parser.add_argument("labels", type=Path)
    parser.add_argument("--sealed", action="store_true", help="run the sealed set; prints totals only")
    add_pin(parser)
    add_extras(parser)
    parser.add_argument("--why", default="", help="the one change this run is testing")
    parser.add_argument("--runs", type=int, default=1, help="assess the set this many times afresh and report how steady the answers are")
    parser.add_argument("--fresh", action="store_true", help="assess every question again; by default answers stored under this same set-up are scored")
    parser.set_defaults(handler=evaluate)

    trial = commands.add_parser("trial", help="measure a set-up of the tool over a whole form, and keep each run")
    actions = trial.add_subparsers(dest="action", required=True)
    run = actions.add_parser("run", help="run a set-up and keep the result under data/trials/<name>/<run>")
    run.add_argument("name", help="a short name for this set-up, such as baseline or pinned")
    add_pin(run)
    add_extras(run)
    run.add_argument("--note", default="", help="a few words on what this set-up is testing")
    run.set_defaults(handler=trial_run)
    rerun = actions.add_parser("rerun", help="run stored set-ups again with the code as it is now, and show what changed")
    rerun.add_argument("names", nargs="*", help="the set-ups to run again")
    rerun.add_argument("--all", action="store_true", help="every set-up on file")
    rerun.set_defaults(handler=trial_rerun)
    for action in (run, rerun):
        action.add_argument("--workers", type=int, default=4, help="questions assessed at once")
        action.add_argument("--form", type=Path, help="the form; found by itself when data/forms holds one PDF")
        action.add_argument("--labels", type=Path, help="the answer key; data/labels/hospice.csv unless named")
    actions.add_parser("list", help="every set-up with its latest numbers and where it is kept").set_defaults(handler=trial_list)
    show = actions.add_parser("show", help="one run's report and folder")
    show.add_argument("trial", help="name, or name@run")
    show.set_defaults(handler=trial_show)
    both = actions.add_parser("compare", help="two runs side by side: what was fixed, what broke, which answers changed")
    both.add_argument("before", help="name, or name@run")
    both.add_argument("after", help="name, or name@run")
    both.set_defaults(handler=trial_compare)

    parser = commands.add_parser("calibrate", help="rate the sentences the answer key accepts against random ones, and set the cut-offs (uses the model)")
    parser.add_argument("pdf", type=Path)
    parser.add_argument("labels", type=Path)
    parser.set_defaults(handler=calibrate_cutoffs)

    parser = commands.add_parser("judge", help="have a second reader check stored answers that have no label (uses the model)")
    parser.add_argument("pdf", type=Path)
    parser.add_argument("labels", type=Path, help="the answer key; only its split column is used")
    parser.add_argument("--tune", action="store_true", help="judge the tune set; the sealed set is the default")
    parser.add_argument("--decide", action="store_true", help="judge with the decision model, a different kind of reader from the one being judged")
    parser.set_defaults(handler=judge)


def labels(args: argparse.Namespace, store: Store) -> None:
    print(Labels.blank(form_questions(args.pdf), set(args.tune) if args.tune is not None else None), end="")


def evaluate(args: argparse.Namespace, store: Store) -> None:
    """Score one set of labelled questions against the key.

    A stored answer is scored only when this same set-up produced it: the same model, prompts, search,
    pinned revisions and reviewers. Anything else is assessed now, so an old answer is never credited
    to a new set-up. `--fresh` and `--runs` assess everything again.
    """
    key, split = Labels.read(args.labels), Split.SEALED if args.sealed else Split.TUNE
    assessor = wiring.assessor(store, args.pin, args.parts)
    answers = Answers(assessor.assess, assessor.produced_by, lambda requirement_id: (store.finding(requirement_id) or (None,))[0], fresh=args.fresh or args.runs > 1)

    history = History(
        EVAL,
        {
            "commit": current_commit(),
            "prompts": prompts.VERSION,
            "model": SETTINGS.writer.name,
            "pinned": " ".join(d.policy.number for d in PinnedPolicies(store, args.pin).documents()),
            "decide": " ".join(args.parts),
        },
    )
    before = history.last(split)
    evaluation, questions = Evaluation(answers, Judge(store.policy_number), history), form_questions(args.pdf)
    if args.runs > 1:  # the same set, several times, nothing changed: how steady are the answers?
        scores = [evaluation.run(questions, key, split, f"{args.why} · run {n} of {args.runs}".strip(" ·")) for n in range(1, args.runs + 1)]
        print(report_consistency(split, Consistency(tuple(scores))))
        return
    score = evaluation.run(questions, key, split, args.why)
    print(report(split, score, before, history.looks(split), len(key.unlabelled)))
    print(f"\nanswers: {len(answers.reused)} stored under this same set-up, {len(answers.assessed)} assessed now")


def trial_run(args: argparse.Namespace, store: Store) -> None:
    run = _trial(args, store, args.name, args.pin, args.parts, args.note)
    print(f"\n{run.report}\n\nkept in {Trials().save(run)}")


def trial_rerun(args: argparse.Namespace, store: Store) -> None:
    trials = Trials()
    for name in trials.names() if args.all else args.names:
        before = trials.load(name)
        after = _trial(args, store, name, list(before.setup.pinned), before.setup.parts, before.setup.note)
        print(f"\n{compare(before, after)}\n\nkept in {trials.save(after)}")


def _trial(args: argparse.Namespace, store: Store, name: str, pins, parts, note: str):
    """The command line's part of a trial: find the form and the key, show progress. The run itself is `run_trial`."""
    run = run_trial(
        store,
        name=name,
        pins=pins,
        parts=parts,
        note=note,
        workers=args.workers,
        progress=progress,
        form=only_file(args.form, FORMS, "*.pdf"),
        labels=only_file(args.labels, ANSWER_KEY.parent, ANSWER_KEY.name),
    )
    progress_done()
    return run


def trial_list(args: argparse.Namespace, store: Store) -> None:
    print(listing(Trials()))


def trial_show(args: argparse.Namespace, store: Store) -> None:
    trials = Trials()
    print(trials.load(args.trial).report)
    print(f"kept in {trials.folder(args.trial)}")


def trial_compare(args: argparse.Namespace, store: Store) -> None:
    trials = Trials()
    print(compare(trials.load(args.before), trials.load(args.after)))


def calibrate_cutoffs(args: argparse.Namespace, store: Store) -> None:
    try:
        found = calibrate(store, form_questions(args.pdf), Labels.read(args.labels).accepted(Split.TUNE), wiring.decision_model(), progress)
    except NothingToCalibrate as nothing:
        progress_done()
        raise SystemExit(f"nothing was saved: {nothing}") from nothing
    progress_done()
    print(found.describe())
    print(f"saved to {wiring.save_cutoffs(found.cutoffs)}")


def judge(args: argparse.Namespace, store: Store) -> None:
    """A second reader checks each stored answer in a set against the whole text of the policies it relies on."""
    questions, split = form_questions(args.pdf), Split.TUNE if args.tune else Split.SEALED
    wanted = Labels.read(args.labels).questions(split)
    verifier, read = QuoteVerifier(store.document), reading_for(store, questions)
    second_reader = DecisionJudge(ClaimScorer(wiring.decision_model(), store), verifier, read, wiring.cutoffs()) if args.decide else ModelJudge(wiring.writer(), verifier, read)

    rows, counts = [], dict.fromkeys(Outcome, 0)
    for requirement in (r for r in questions if r.label in wanted):
        stored = store.finding(requirement.id)
        progress(f"judging {requirement.label}")
        try:
            opinion = second_reader.judge(requirement, stored[0]) if stored else None
        except Exception as error:
            opinion, stored = None, None
            print(f"\ncould not judge {requirement.label}: {error}")
        outcome = Outcome(opinion.outcome) if opinion else Outcome.UNASSESSED
        counts[outcome] += 1
        missed = opinion.missed if opinion else None
        rows.append(
            {
                "question": requirement.label,
                "tool": stored[0].verdict.value if stored else "",
                "judge": outcome.value,
                "reason": opinion.reason if opinion else "no stored answer to judge; run stats first",
                "missed_policy": store.policy_number(missed.document_id) if missed else "",
                "missed_page": missed.page if missed else "",
                "missed_quote": " ".join(missed.quote.split()) if missed else "",
            }
        )
    progress_done()

    out = EVAL / "judge" / f"{split}.csv"
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="") as file:
        sheet = csv.DictWriter(file, fieldnames=list(rows[0]) if rows else ["question"])
        sheet.writeheader()
        sheet.writerows(rows)
    print(f"second reader ({'decision model' if args.decide else 'writing model'}) · {split} set · {len(rows)} questions")
    print("   ".join(f"{outcome.value.replace('_', ' ')} {count}" for outcome, count in counts.items()))
    for row in rows:
        if row["judge"] != Outcome.AGREE:
            where = f" [{row['missed_policy']} p{row['missed_page']}]" if row["missed_policy"] else ""
            print(f"  {row['question']} ({row['tool']}) {row['judge'].replace('_', ' ')}{where}: {row['reason']}")
    print(f"every row, with reasons: {out}")
