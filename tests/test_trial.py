"""Trials on disk, and comparing two of them."""

from readily.domain import Citation, Claim, Finding, Verdict
from readily.measure.evaluate import Outcome
from readily.measure.judge import Opinion
from readily.measure.trial import Setup, Trial, Trials, compare, listing


def setup(name: str, when: str = "2026-12-08T10:00:00+00:00") -> Setup:
    return Setup(name, when, "abc1234", "prompts1", "writer", "decider", ("GG.1503",), ("second",), 0.6, 0.2, "a note")


def finding(verdict: Verdict) -> Finding:
    quote = Citation("doc", 3, "words on the page") if verdict is Verdict.MET else None
    return Finding("req", verdict, (Claim("a claim", quote),), "why")


def trial(name: str, **answers: Verdict | None) -> Trial:
    found = {q: finding(v) if v else None for q, v in answers.items()}
    outcomes = {q: Outcome.AGREE if v is Verdict.MET else Outcome.TOO_STRICT for q, v in answers.items() if q != "Q9"}
    return Trial(setup(name), found, outcomes, {"Q9": Opinion("agree", "fine")}, "the report")


def test_a_run_is_kept_in_its_own_folder_and_read_back_whole(tmp_path):
    trials = Trials(tmp_path)
    saved = trial("baseline", Q1=Verdict.MET, Q2=Verdict.NOT_FOUND, Q9=None)
    folder = trials.save(saved)

    assert folder == tmp_path / "baseline" / "20261208-100000" and saved.ref == "baseline@20261208-100000"
    assert sorted(p.name for p in folder.iterdir()) == ["answers.json", "report.txt", "scores.json", "setup.json"]
    assert trials.load("baseline") == Trial(saved.setup, saved.answers, saved.outcomes, saved.opinions, "the report\n")


def test_running_a_set_up_again_keeps_both_runs_and_the_name_means_the_latest(tmp_path):
    trials = Trials(tmp_path)
    first = trial("baseline", Q1=Verdict.MET, Q2=Verdict.NOT_FOUND)
    again = Trial(setup("baseline", "2026-12-09T08:30:00+00:00"), {"Q1": finding(Verdict.MET), "Q2": finding(Verdict.MET)}, {"Q1": Outcome.AGREE, "Q2": Outcome.AGREE}, {}, "later")
    trials.save(first)
    trials.save(again)

    assert trials.runs("baseline") == ["20261208-100000", "20261209-083000"] and trials.names() == ["baseline"]
    assert trials.load("baseline").report == "later\n"
    assert trials.load("baseline@20261208-100000").outcomes["Q2"] is Outcome.TOO_STRICT

    header, older, newer = (tmp_path / "index.csv").read_text().splitlines()
    assert header.startswith("trial,run,commit,pinned,decision model,evidence found,") and header.endswith(",folder")
    assert older.startswith("baseline,20261208-100000,") and newer.endswith("baseline/20261209-083000")
    assert "baseline" in listing(trials) and str(tmp_path / "baseline" / "20261209-083000") in listing(trials)
    assert "no trials yet" in listing(Trials(tmp_path / "empty"))


def test_an_unknown_trial_or_run_says_which_exist(tmp_path):
    trials = Trials(tmp_path)
    trials.save(trial("baseline", Q1=Verdict.MET))
    for wrong in ("nope", "baseline@19990101-000000"):
        try:
            trials.load(wrong)
        except FileNotFoundError as error:
            assert "baseline" in str(error)
        else:
            raise AssertionError("a missing trial was loaded")


def test_two_trials_are_compared_side_by_side_with_what_changed():
    before = trial("baseline", Q1=Verdict.MET, Q2=Verdict.NOT_FOUND, Q10=Verdict.MET)
    after = trial("pinned", Q1=Verdict.MET, Q2=Verdict.MET, Q10=Verdict.NOT_FOUND)
    text = compare(before, after)

    assert text.splitlines()[:2] == ["before: baseline@20261208-100000", "after:  pinned@20261208-100000"]
    assert "labelled questions fixed (1): Q2" in text and "labelled questions broken (1): Q10" in text
    assert "answers that changed: 2 of 3" in text
    assert "Q2: not found → evidence found" in text and "Q10: evidence found → not found" in text
    assert compare(before, before).count("+") == 0  # nothing changed, so no differences are marked
