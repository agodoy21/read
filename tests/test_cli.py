"""The command line and the workflows it hands off to. No model is called."""

import time

import pytest

from readily import wiring
from readily.cli import build_parser, main
from readily.cli.common import comma_list
from readily.core.review import assess_all
from readily.domain import Citation, Claim, Finding, Requirement, Verdict
from readily.measure.calibrate import NothingToCalibrate, calibrate
from readily.measure.evaluate import Answers, Label, Labels, Split
from readily.measure.judge import reading_for


def question(name: str) -> Requirement:
    return Requirement(f"id-{name}", f"Does the P&P state {name}?", "plan", Citation("form", 1, "q"), label=name)


def test_every_command_names_the_function_that_runs_it():
    parser = build_parser()
    samples = [
        "load data",
        "search hospice",
        "commitments",
        "tag",
        "demo",
        "serve",
        "form f.pdf",
        "check f.pdf",
        "stats f.pdf",
        "guide g.pdf",
        "guide-tags g.pdf",
        "labels f.pdf",
        "evaluate f.pdf key.csv",
        "calibrate f.pdf key.csv",
        "judge f.pdf key.csv",
        "trial run baseline",
        "trial rerun baseline",
        "trial list",
        "trial show baseline",
        "trial compare a b",
    ]
    for line in samples:
        assert callable(parser.parse_args(line.split()).handler), line


def test_shared_options_mean_the_same_on_every_command():
    parser = build_parser()
    args = parser.parse_args("check f.pdf --only Q1,Q2 --pin GG.1503,GG.1508 --decide".split())
    assert (args.only, args.pin, args.parts) == (["Q1", "Q2"], ["GG.1503", "GG.1508"], wiring.DECIDES)
    assert parser.parse_args("trial run x --decide second,sentences".split()).parts == ("second", "sentences")
    assert parser.parse_args("stats f.pdf".split()).parts == () and parser.parse_args("stats f.pdf".split()).pin == []
    assert parser.parse_args("judge f.pdf key.csv --decide".split()).decide is True  # here it is a switch, not a list
    assert comma_list(" Q1, Q2 ,,Q3 ") == ["Q1", "Q2", "Q3"]
    with pytest.raises(SystemExit):
        parser.parse_args("check f.pdf --decide nonsense".split())


def test_a_command_runs_from_a_list_of_words(tmp_path, capsys):
    main(["--db", str(tmp_path / "t.sqlite"), "commitments"])
    assert "policies with commitments 0" in capsys.readouterr().out


def test_many_are_assessed_at_once_in_order_and_a_failure_is_a_result():
    def assess(requirement: Requirement) -> Finding:
        time.sleep(0.03 if requirement.label == "Q1" else 0)  # the first finishes last
        if requirement.label == "Q2":
            raise RuntimeError("model down")
        return Finding(requirement.id, Verdict.NOT_FOUND, (Claim("a claim", None),), "")

    results = list(assess_all(assess, [question("Q1"), question("Q2"), question("Q3")], workers=3))
    assert [r.requirement.label for r in results] == ["Q1", "Q2", "Q3"]
    assert [bool(r.finding) for r in results] == [True, False, True] and results[1].error == "model down"


def test_a_stored_answer_is_scored_only_when_this_same_setup_produced_it():
    old = Finding("id-Q1", Verdict.MET, (Claim("a claim", None),), "", produced_by="model / prompts old")
    same = Finding("id-Q2", Verdict.MET, (Claim("a claim", None),), "", produced_by="model / prompts new")
    fresh = lambda requirement: Finding(requirement.id, Verdict.NOT_FOUND, (Claim("a claim", None),), "", produced_by="model / prompts new")  # noqa: E731
    answers = Answers(fresh, "model / prompts new", {"id-Q1": old, "id-Q2": same}.get)
    assert answers(question("Q1")).verdict is Verdict.NOT_FOUND  # produced under other prompts, so assessed now
    assert answers(question("Q2")) is same and answers(question("Q3")).verdict is Verdict.NOT_FOUND
    assert (answers.reused, answers.assessed) == (["Q2"], ["Q1", "Q3"])
    again = Answers(fresh, "model / prompts new", {"id-Q2": same}.get, fresh=True)
    assert again(question("Q2")) is not same and again.reused == []


def test_the_answer_key_says_which_questions_are_in_a_set_and_which_quotes_it_accepts(tmp_path):
    key = tmp_path / "key.csv"
    key.write_text(
        "question,split,verdict,policy,page,note,text,quote\n"
        "Q1,tune,met,GG.1503,2,,,The plan shall provide hospice.\n"
        "Q1,tune,met,GG.1503,3,,,Hospice is provided on election.\n"
        "Q2,tune,not_found,,,,,\n"
        "Q3,sealed,,,,,,\n"
    )
    labels = Labels.read(key)
    assert labels.questions(Split.TUNE) == {"Q1", "Q2"} and labels.questions(Split.SEALED) == {"Q3"}  # an unanswered question is still in its set
    assert labels.accepted(Split.TUNE) == {"Q1": (("GG.1503", "The plan shall provide hospice."), ("GG.1503", "Hospice is provided on election."))}
    assert Labels([Label("Q9", Split.TUNE, Verdict.NOT_FOUND, frozenset())]).questions(Split.TUNE) == {"Q9"}


def test_calibration_refuses_to_fit_cutoffs_from_nothing(store, hospice):
    accepted = {"Q1": (("GG.1503", "The plan shall provide hospice services upon Member election"),)}
    with pytest.raises(NothingToCalibrate, match="Run `stats`"):
        calibrate(store, [question("Q1")], accepted, model=None)  # no stored answer, so the model is never asked


def test_every_second_reader_is_shown_the_main_policy_and_what_the_answer_quotes(store, hospice):
    asked = Requirement("r1", "Does the P&P state hospice is provided upon Member election?", "plan", Citation("form", 1, "q"), label="Q1")
    read = reading_for(store, [asked])
    silent = Finding("r1", Verdict.NOT_FOUND, (Claim("a claim", None),), "")
    assert {p.document_id for p in read(silent)} == {hospice.id}  # the policy most questions point at, even when nothing is quoted
