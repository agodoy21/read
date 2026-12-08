"""The evaluation code: the answer key, the judge, the score, the history and a run. No model."""

import pytest

from readily.domain import Citation, Claim, Finding, Requirement, Verdict
from readily.measure.evaluate import Consistency, Evaluation, History, Judge, Label, LabelError, Labels, Outcome, Score, Split, report, report_consistency

MET, PARTIAL, NOT_FOUND, CONFLICT = Verdict.MET, Verdict.PARTIAL, Verdict.NOT_FOUND, Verdict.CONFLICT
PLACE = frozenset({("GG.1503", 3)})
judge = Judge(lambda document_id: {"doc-1503": "GG.1503", "doc-1504": "GG.1504"}.get(document_id))


def finding(verdict, *quoted: tuple[str, int]) -> Finding:
    claims = tuple(Claim("a claim", Citation(document_id, page, "words")) for document_id, page in quoted)
    return Finding("req", verdict, claims or (Claim("a claim", None),), "")


def label(verdict, places=PLACE, split=Split.TUNE, question="Q1") -> Label:
    return Label(question, split, verdict, frozenset() if verdict is NOT_FOUND else places)


def question(name: str) -> Requirement:
    return Requirement(f"id-{name}", f"Text of {name}", "plan", Citation("form", 1, "q"), label=name)


@pytest.mark.parametrize(
    ("tool", "truth", "expected"),
    [
        (MET, MET, Outcome.AGREE),
        (NOT_FOUND, NOT_FOUND, Outcome.AGREE),
        (MET, PARTIAL, Outcome.TOO_GENEROUS),
        (PARTIAL, NOT_FOUND, Outcome.TOO_GENEROUS),
        (MET, CONFLICT, Outcome.TOO_GENEROUS),  # it would submit an answer the policy contradicts
        (NOT_FOUND, CONFLICT, Outcome.TOO_GENEROUS),  # it did not see the contradiction
        (PARTIAL, MET, Outcome.TOO_STRICT),
        (NOT_FOUND, PARTIAL, Outcome.TOO_STRICT),
        (CONFLICT, MET, Outcome.TOO_STRICT),
    ],
)
def test_the_tool_above_the_label_is_too_generous_and_below_it_too_strict(tool, truth, expected):
    quoted = [("doc-1503", 3)] if tool in (MET, PARTIAL) else []
    assert judge.judge(finding(tool, *quoted), label(truth)) is expected


def test_the_right_verdict_from_a_place_the_key_does_not_list_is_set_aside_for_a_person():
    assert judge.judge(finding(MET, ("doc-1504", 3)), label(MET)) is Outcome.OTHER_PLACE
    assert judge.judge(finding(MET, ("doc-1503", 9)), label(MET)) is Outcome.OTHER_PLACE
    assert judge.judge(finding(MET, ("doc-1503", 9)), label(PARTIAL)) is Outcome.TOO_GENEROUS  # the verdict decides first


def test_a_quote_one_page_off_the_label_is_accepted():
    assert judge.judge(finding(MET, ("doc-1503", 4)), label(MET)) is Outcome.AGREE


def test_a_question_the_tool_failed_on_is_unassessed():
    assert judge.judge(None, label(MET)) is Outcome.UNASSESSED


def key(tmp_path, *rows: str):
    path = tmp_path / "labels.csv"
    path.write_text("question,split,verdict,policy,page,note,text\n" + "\n".join(rows) + "\n")
    return path


def test_the_answer_key_merges_the_places_of_one_question(tmp_path):
    labels = Labels.read(key(tmp_path, "Q3,tune,met,GG.1503,3,,", "Q3,tune,met,GG.1504,7,same wording,", "Q9,sealed,Not Found,,,,", "Q12,sealed,,,,,"))
    assert labels.of(Split.TUNE)["Q3"].places == {("GG.1503", 3), ("GG.1504", 7)}
    assert labels.of(Split.SEALED)["Q9"].verdict is NOT_FOUND
    assert labels.unlabelled == {"Q12"}  # no verdict yet: left out, and counted


@pytest.mark.parametrize(
    ("rows", "message"),
    [
        (["Q1,tune,met,GG.1503,3,,", "Q1,sealed,met,GG.1503,3,,"], "line 3: Q1 is already tune / met"),
        (["Q1,tune,met,GG.1503,3,,", "Q1,tune,partial,GG.1503,3,,"], "line 3: Q1 is already tune / met"),
        (["Q1,tune,not_found,GG.1503,3,,"], "line 2: Q1 is not found, so it cannot name a place"),
        (["Q1,tune,met,,,,"], "line 2: Q1 is met, so say where"),
        (["Q1,tune,met,GG.1503,three,,"], "line 2: give a policy and a page number together"),
        (["Q1,tune,sure,GG.1503,3,,"], "line 2: 'sure' is not a valid Verdict"),
    ],
)
def test_an_unusable_line_is_refused_with_its_number(tmp_path, rows, message):
    with pytest.raises(LabelError, match=message):
        Labels.read(key(tmp_path, *rows))


def test_a_blank_answer_key_lists_every_question_with_its_set(tmp_path):
    questions = [question(f"Q{n}") for n in range(1, 9)]
    named = Labels.blank(questions, tune={"Q1", "Q2"}).splitlines()
    assert named[0] == "question,split,verdict,policy,page,note,text"
    assert named[1].startswith("Q1,tune,") and named[3].startswith("Q3,sealed,")

    by_hash = Labels.blank(questions)
    assert by_hash == Labels.blank(questions)  # the same split every time; nobody picks it
    assert {"tune", "sealed"} == {line.split(",")[1] for line in by_hash.splitlines()[1:]}


def test_a_score_says_what_was_fixed_and_what_broke():
    before = Score({"Q1": Outcome.AGREE, "Q2": Outcome.TOO_STRICT, "Q10": Outcome.TOO_STRICT})
    after = Score({"Q1": Outcome.TOO_GENEROUS, "Q2": Outcome.AGREE, "Q10": Outcome.AGREE, "Q11": Outcome.AGREE})
    assert after.fixed_since(before) == ["Q2", "Q10"]  # Q11 is new, so it is neither
    assert after.broken_since(before) == ["Q1"]
    assert after.agreement == 0.75


def test_a_run_scores_one_set_and_survives_a_failed_question(tmp_path):
    labels = Labels([label(MET, question="Q1"), label(NOT_FOUND, question="Q2"), label(MET, question="Q3", split=Split.SEALED)])

    def assess(requirement: Requirement) -> Finding:
        if requirement.label == "Q2":
            raise RuntimeError("model down")
        return finding(MET, ("doc-1503", 3))

    history = History(tmp_path, {"commit": "abc1234"})
    score = Evaluation(assess, judge, history).run([question("Q1"), question("Q2"), question("Q3")], labels, Split.TUNE, why="baseline")

    assert score.outcomes == {"Q1": Outcome.AGREE, "Q2": Outcome.UNASSESSED}  # the sealed question was not touched
    assert history.last(Split.TUNE) == score and history.last(Split.SEALED) is None
    assert history.looks(Split.TUNE) == 1
    header, row = (tmp_path / "history.csv").read_text().splitlines()
    assert header == "when,split,questions,agree,too_generous,too_strict,other_place,unassessed,why,commit"
    assert row.endswith(",tune,2,1,0,0,0,1,baseline,abc1234")


def test_a_label_for_a_question_the_form_lacks_is_an_error(tmp_path):
    with pytest.raises(LabelError, match="Q7"):
        Evaluation(lambda r: finding(MET), judge, History(tmp_path, {})).run([question("Q1")], Labels([label(MET, question="Q7")]), Split.TUNE)


def test_the_report_names_questions_for_tune_and_only_counts_for_sealed():
    before = Score({"Q1": Outcome.TOO_STRICT, "Q2": Outcome.AGREE})
    after = Score({"Q1": Outcome.AGREE, "Q2": Outcome.TOO_GENEROUS})

    tune = report(Split.TUNE, after, before, looks=2, unlabelled=1)
    assert "agreement 50%" in tune and "fixed Q1   broken Q2" in tune and "too generous:  Q2" in tune
    assert "1 question in the answer key have no verdict yet" in tune

    sealed = report(Split.SEALED, after, before, looks=3)
    assert "fixed 1   broken 1" in sealed and "run 3 times" in sealed
    assert "Q1" not in sealed and "Q2" not in sealed


def test_identical_runs_show_which_answers_are_steady_and_how_big_the_noise_is():
    A, S, G = Outcome.AGREE, Outcome.TOO_STRICT, Outcome.TOO_GENEROUS
    runs = Consistency(
        (
            Score({"Q1": A, "Q2": A, "Q3": S, "Q10": S, "Q11": G}),
            Score({"Q1": A, "Q2": S, "Q3": S, "Q10": A, "Q11": G}),
            Score({"Q1": A, "Q2": A, "Q3": S, "Q10": A, "Q11": G}),
        )
    )
    assert runs.unsteady == {"Q2": (A, S, A), "Q10": (S, A, A)}
    assert runs.steady == {A: 1, G: 1, S: 1}
    assert runs.steadiness == 0.6
    assert runs.noise == 1  # 2, 2 and 3 questions agree

    tune = report_consistency(Split.TUNE, runs)
    assert "agree per run: 2  2  3" in tune and "steady: 3 of 5" in tune
    assert "Q2: agree / too strict / agree" in tune and "noise: 1 question between" in tune
    assert "Q2" not in report_consistency(Split.SEALED, runs)  # sealed questions are never named


def test_runs_that_all_match_have_no_noise():
    same = Score({"Q1": Outcome.AGREE, "Q2": Outcome.TOO_STRICT})
    runs = Consistency((same, same))
    assert runs.unsteady == {} and runs.steadiness == 1.0 and runs.noise == 0
