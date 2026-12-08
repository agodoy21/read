"""The second reader. A fake model answers; the rule under test is what code does with its opinion."""

from conftest import FakeModel

from readily.core.verify import QuoteVerifier
from readily.domain import Citation, Claim, Finding, Requirement, Verdict
from readily.infra.codec import decode, schema
from readily.measure.judge import ModelJudge, Opinion, Ruling, describe

QUESTION = Requirement("req-1", "Does the P&P state hospice is provided on election, within 24 hours?", "plan", Citation("form", 1, "q"))


def answer(hospice) -> Finding:
    proven = Citation(hospice.id, 1, "The plan shall provide hospice services upon Member election")
    return Finding("req-1", Verdict.PARTIAL, (Claim("Provided on election", proven), Claim("Within 24 hours", None)), "")


def judge_with(store, hospice, opinion):
    model = FakeModel(opinion)
    judge = ModelJudge(model, QuoteVerifier(store.document), lambda finding: store.passages_of(hospice.id))
    return judge.judge(QUESTION, answer(hospice)), model.prompts[0]


def test_the_judge_reads_the_whole_policy_and_the_tools_answer(store, hospice):
    opinion, prompt = judge_with(store, hospice, Opinion("agree", "Both claims are judged correctly."))
    assert opinion.outcome == "agree"
    assert "Verdict: partly found" in prompt and "2. Within 24 hours\n   NOT PROVEN" in prompt
    assert "remain enrolled" in prompt  # text the tool never quoted is in front of the judge


def test_too_strict_counts_only_when_the_missed_passage_is_on_the_page(store, hospice):
    real = Citation(hospice.id, 1, "within 24 hours of the request")
    opinion, _ = judge_with(store, hospice, Opinion("too_strict", "Claim 2 is stated.", real))
    assert opinion.outcome == "too_strict" and opinion.missed.page == 1

    invented = Citation(hospice.id, 1, "within the hour, every single time, no matter what")
    opinion, _ = judge_with(store, hospice, Opinion("too_strict", "Claim 2 is stated.", invented))
    assert opinion.outcome == "agree" and "not on the page" in opinion.reason and opinion.missed is None


def test_too_generous_needs_no_quote(store, hospice):
    opinion, _ = judge_with(store, hospice, Opinion("too_generous", "Claim 1's quote says nothing about election."))
    assert opinion.outcome == "too_generous"


def test_the_reply_schema_allows_only_the_three_rulings():
    assert schema(Opinion)["properties"]["outcome"] == {"type": "string", "enum": ["agree", "too_generous", "too_strict"]}
    assert decode(Opinion, {"outcome": "too_strict", "reason": ""}).outcome is Ruling.TOO_STRICT
    try:
        decode(Opinion, {"outcome": "maybe", "reason": ""})
    except ValueError as error:
        assert "maybe" in str(error)
    else:
        raise AssertionError("an unknown outcome was accepted")


def test_the_answer_is_described_with_its_quotes_and_conflicts(hospice):
    conflict = Citation(hospice.id, 1, "within 24 hours of the request")
    finding = Finding("r", Verdict.CONFLICT, (Claim("Within 48 hours", None, conflict),), "")
    text = describe(finding)
    assert "Verdict: conflict" in text and "NOT PROVEN" in text and "CONFLICT reported: [document_id: " in text
