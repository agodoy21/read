"""Where to look by hand: the searches offered first for one row. No model is asked."""

from readily.core.leads import amounts_in, key_words, leads_for
from readily.core.sources import Extraction
from readily.demo import FORM_ID, seed
from readily.domain import Citation, Claim, Finding, Requirement, Verdict


def test_the_words_every_question_has_are_left_out_of_a_search():
    assert key_words("Does the P&P state that the MCP must clarify how Members may access hospice care within 14 days?") == "access hospice care days"
    assert key_words("one two three four five six seven eight nine ten eleven", most=3) == "one two three"


def test_a_count_of_time_is_read_the_way_a_policy_writes_it():
    said = "within twenty-four (24) hours, five calendar days, 5 business days, by the next business day, one year, in a timely manner"
    assert amounts_in(said) == ["24 hours", "five calendar days", "5 business days", "next business day", "one year"]
    assert amounts_in("as soon as possible") == []


def test_a_row_is_offered_its_unproven_claims_its_deadline_the_policies_already_quoted_and_the_whole_question(store, library):
    seed(store, library)
    policy = library.current()[0]
    requirement = Requirement("r1", "Does the P&P state that the plan responds to a hospice referral within 24 hours and keeps a record?", "plan", Citation("form", 1, ""), label="Q1")
    finding = Finding(
        "r1",
        Verdict.PARTIAL,
        (
            Claim("The plan keeps a record of each hospice referral.", Citation(policy.id, 1, "keeps a record")),
            Claim("The plan responds to a hospice referral within 24 hours.", None),
        ),
        "one of two",
    )
    leads = leads_for(requirement, finding, store)
    assert [lead.label for lead in leads] == ["Claim 2, not found", "The deadline: 24 hours", f"Only in {policy.policy.number}, where the tool found something", "The whole question"]
    assert leads[0].query == "responds hospice referral hours" and not leads[0].policy
    assert leads[1].measured and leads[1].query.startswith("24 hours ")
    assert leads[2].policy == policy.policy.number and leads[2].query == leads[0].query  # the same words, inside the policy that gave part of it

    store.save_term("hospice referral", "hospice request")  # a term she has confirmed
    assert "In the policy's own terms" in [lead.label for lead in leads_for(requirement, finding, store)]
    assert [lead.label for lead in leads_for(requirement, None, store)][-1] == "The whole question"  # a row never assessed still has somewhere to start


def test_every_row_of_a_review_has_somewhere_to_start(store, library):
    seed(store, library)
    for requirement in store.extraction(FORM_ID, Extraction).requirements:
        found = store.finding(requirement.id)
        assert leads_for(requirement, found[0] if found else None, store)
