"""The numbers for a run. No model: findings are built by hand, quotes are checked against a real page."""

from readily.core.verify import QuoteVerifier
from readily.domain import Citation, Claim, Finding, Verdict
from readily.measure.stats import Runs, changes, render, summarise

REAL = "The plan shall provide hospice services upon Member election"


def test_a_summary_counts_answers_claims_and_quotes_and_rechecks_every_quote(store, hospice):
    real, invented = Citation(hospice.id, 1, REAL), Citation(hospice.id, 1, "words that are nowhere in the policy at all")
    findings = {
        "Q1": Finding("a", Verdict.MET, (Claim("one", real), Claim("two", real)), "", term_questions=("same term?",)),
        "Q2": Finding("b", Verdict.PARTIAL, (Claim("one", invented), Claim("two", None)), ""),
        "Q3": Finding("c", Verdict.NOT_FOUND, (Claim("one", None),), ""),
        "Q4": None,  # the tool failed on this one
    }
    summary = summarise(findings, QuoteVerifier(store.document), lambda document_id: store.document(document_id).policy.number)

    assert (summary.questions, summary.assessed, summary.failed) == (4, 3, 1)
    assert summary.verdicts == {Verdict.MET: 1, Verdict.PARTIAL: 1, Verdict.NOT_FOUND: 1, Verdict.CONFLICT: 0}
    assert (summary.claims, summary.proven, summary.claims_per_question) == (5, 3, 2)
    assert (summary.quotes, summary.quotes_found_again) == (3, 2)  # the invented quote is caught
    assert summary.sources == (("GG.1503", 3),) and summary.term_questions == 1

    text = render(summary, "Form", changed=["Q2: not found → partly found"], since=" (7 Dec)")
    assert "evidence found    1   33%" in text and "found again on their page 2 (67%)" in text
    assert "since the last run (7 Dec): 1 changed" in text and "Q2: not found → partly found" in text


def test_runs_are_kept_and_the_next_one_says_what_changed(tmp_path):
    runs = Runs(tmp_path)
    assert runs.last() is None
    runs.save({"Q1": Verdict.NOT_FOUND, "Q2": Verdict.MET, "Q3": None}, note="baseline")

    before, which = runs.last()
    assert "baseline" in which
    now = {"Q1": Verdict.PARTIAL, "Q2": Verdict.MET, "Q3": Verdict.MET, "Q9": Verdict.MET}
    assert changes(now, before) == ["Q1: not found → partly found", "Q3: could not assess → evidence found"]


def test_a_run_with_nothing_assessed_still_prints(store):
    summary = summarise({"Q1": None}, QuoteVerifier(store.document), lambda document_id: "")
    assert "assessed 0   could not assess 1" in render(summary, "Form")
