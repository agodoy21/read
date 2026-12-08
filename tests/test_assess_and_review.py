from datetime import date, datetime

import pytest
from conftest import FakeModel, policy

from readily.core.assess import Assessor, Draft, DraftClaim, DraftClaims, settle
from readily.core.review import ComplianceReview
from readily.core.search import Glossary, KeywordRetriever, PinnedPolicies, likely_policies
from readily.core.sources import Extraction, SectionResult
from readily.core.verify import QuoteVerifier
from readily.domain import Citation, Claim, Decision, Document, Requirement, Verdict

EVIDENCE = Citation("x", 1, "quote")
REQUIREMENT = Requirement(
    "req-1", "Does the P&P state hospice is provided on election, within 24 hours?", "plan", Citation("form", 1, "q")
)


@pytest.mark.parametrize(
    ("proven", "total", "conflicts", "expected"),
    [
        (2, 2, 0, Verdict.MET),
        (1, 2, 0, Verdict.PARTIAL),
        (0, 2, 0, Verdict.NOT_FOUND),
        (2, 2, 1, Verdict.CONFLICT),
        (0, 1, 1, Verdict.CONFLICT),
    ],
)
def test_the_verdict_is_a_count_of_proven_claims(proven, total, conflicts, expected):
    claims = [Claim("c", EVIDENCE if n < proven else None, EVIDENCE if n < conflicts else None) for n in range(total)]
    assert settle(claims) == expected


def assessor(store, model) -> Assessor:
    return Assessor(KeywordRetriever(store), model, QuoteVerifier(store.document), Glossary(store))


def real(hospice: Document, quote: str) -> Citation:
    return Citation(hospice.id, 1, quote)


def replies(texts, *answers, **extra):
    """The two replies one assessment needs: the claims, then an answer for each."""
    return DraftClaims(tuple(texts)), Draft(tuple(answers), **extra)


def answer(number, evidence=None, conflict=None) -> DraftClaim:
    return DraftClaim(number, evidence, conflict)


ON_ELECTION = "shall provide hospice services upon Member election"
TWO_CLAIMS = ("hospice on election", "within 24 hours")


def test_every_claim_proven_is_met(store, hospice):
    model = FakeModel(
        *replies(
            TWO_CLAIMS,
            answer(1, real(hospice, ON_ELECTION)),
            answer(2, real(hospice, "within 24 hours of the request")),
        )
    )
    finding = assessor(store, model).assess(REQUIREMENT)
    assert finding.verdict == Verdict.MET
    assert [claim.text for claim in finding.claims] == list(TWO_CLAIMS)
    assert finding.near_misses == ()
    assert finding.produced_by.startswith("fake / prompts ")


def test_an_invented_quote_loses_its_claim_and_lowers_the_verdict(store, hospice):
    model = FakeModel(
        *replies(
            TWO_CLAIMS,
            answer(1, real(hospice, ON_ELECTION)),
            answer(2, real(hospice, "responds to every request within 12 hours of receipt")),
        )
    )
    finding = assessor(store, model).assess(REQUIREMENT)
    assert finding.verdict == Verdict.PARTIAL
    assert [bool(claim.evidence) for claim in finding.claims] == [True, False]
    assert finding.near_misses, "an unproven claim shows what search did find"


def test_nothing_proven_is_not_found(store, hospice):
    finding = assessor(store, FakeModel(*replies(["hospice on election"], answer(1)))).assess(REQUIREMENT)
    assert finding.verdict == Verdict.NOT_FOUND


def test_a_real_contradiction_is_a_conflict_and_an_invented_one_is_ignored(store, hospice):
    proven = real(hospice, "Members who elect hospice remain enrolled")
    invented = Citation(hospice.id, 1, "Members who elect hospice are disenrolled at once")
    model = FakeModel(*replies(["stays enrolled"], answer(1, proven, invented)))
    assert assessor(store, model).assess(REQUIREMENT).verdict == Verdict.MET
    actual = real(hospice, "within 24 hours of the request")
    finding = assessor(store, FakeModel(*replies(["stays enrolled"], answer(1, proven, actual)))).assess(REQUIREMENT)
    assert finding.verdict == Verdict.CONFLICT
    assert finding.claims[0].conflict == actual, "the conflict stays with the claim it contradicts"


def test_no_claims_is_an_error(store, hospice):
    with pytest.raises(ValueError, match="no claims"):
        assessor(store, FakeModel(DraftClaims(()))).assess(REQUIREMENT)


def test_a_claim_the_model_skips_is_unproven_and_answers_follow_their_numbers(store, hospice):
    model = FakeModel(*replies(TWO_CLAIMS, answer(2, real(hospice, "within 24 hours of the request"))))
    finding = assessor(store, model).assess(REQUIREMENT)
    assert [bool(claim.evidence) for claim in finding.claims] == [False, True]
    assert finding.verdict == Verdict.PARTIAL


def test_each_claim_is_searched_for_separately(store, library, hospice):
    library.add(policy("GG.1601", "II. POLICY\n\nA transfer summary is signed by the physician once per election period."))
    model = FakeModel(*replies(["hospice on election", "transfer summary once per election period"], answer(1), answer(2)))
    assessor(store, model).assess(REQUIREMENT)
    shown = model.prompts[1]
    assert "transfer summary is signed" in shown, "the second claim brought in a passage the question alone would not"
    assert "1. hospice on election\n2. transfer summary once per election period" in shown


def test_confirmed_terms_widen_the_search(store, library):
    library.add(policy("GG.1508", "II. POLICY\n\nA post-service review is completed within 14 days."))
    retriever, glossary = KeywordRetriever(store), Glossary(store)
    assert retriever.search(glossary.expand("retrospective request"), 5) == []
    glossary.confirm("retrospective request", "post-service review")
    assert retriever.search(glossary.expand("retrospective request"), 5)


class OneRequirement:
    def requirements(self, document):
        return Extraction((SectionResult("Q1", 1, False, (REQUIREMENT,), None),))


ONE = DraftClaims(("on election",))
UNPROVEN = Draft((DraftClaim(1),))


def proven(hospice):
    return Draft((DraftClaim(1, real(hospice, ON_ELECTION)),))


def review(store, library, model) -> ComplianceReview:
    return ComplianceReview(OneRequirement(), assessor(store, model), store, library)


def run(store, library, model):
    return [finding for _, finding in review(store, library, model).run(FORM)]


def decide(store, verdict=Verdict.MET):
    store.record_decision(Decision(REQUIREMENT.id, verdict, "checked", datetime(2026, 12, 7, 12, 0)))


FORM = Document("form", "form.pdf", ("q",))


def test_an_undecided_finding_is_assessed_again(store, library, hospice):
    model = FakeModel(ONE, proven(hospice), ONE, proven(hospice))
    run(store, library, model)
    run(store, library, model)
    assert len(model.prompts) == 4


def test_a_decided_finding_is_reused_while_its_policy_is_current(store, library, hospice):
    model = FakeModel(ONE, proven(hospice))
    run(store, library, model)
    decide(store)
    library.add(policy("GG.1550", "II. POLICY\n\nAn unrelated policy is added."))
    assert run(store, library, model)[0].verdict == Verdict.MET
    assert len(model.prompts) == 2


def test_a_decided_finding_is_reassessed_when_its_policy_is_revised(store, library, hospice):
    model = FakeModel(ONE, proven(hospice), ONE, UNPROVEN)
    run(store, library, model)
    decide(store)
    library.add(policy("GG.1503", "II. POLICY\n\nHospice is now covered elsewhere.", revised=date(2025, 6, 1)))
    assert run(store, library, model)[0].verdict == Verdict.NOT_FOUND
    assert len(model.prompts) == 4


def test_a_decided_not_found_is_reused_only_while_the_library_is_unchanged(store, library, hospice):
    model = FakeModel(ONE, UNPROVEN, ONE, UNPROVEN)
    run(store, library, model)
    decide(store, Verdict.NOT_FOUND)
    run(store, library, model)
    assert len(model.prompts) == 2
    library.add(policy("GG.1550", "II. POLICY\n\nA new policy that might hold the answer."))
    run(store, library, model)
    assert len(model.prompts) == 4


def test_decisions_are_appended_and_the_last_is_in_force(store):
    decide(store, Verdict.NOT_FOUND)
    decide(store, Verdict.MET)
    assert [d.verdict for d in store.decisions(REQUIREMENT.id)] == [Verdict.NOT_FOUND, Verdict.MET]


# Pinned policies

UNRELATED = Requirement("req-9", "Does the P&P describe zebra crossings?", "plan", Citation("form", 1, "q"))


def test_a_pinned_policy_is_read_whole_even_when_search_finds_nothing(store, hospice):
    def prompt_with(pinned):
        model = FakeModel(DraftClaims(("Zebra crossings are described",)), Draft((DraftClaim(1),)))
        Assessor(KeywordRetriever(store), model, QuoteVerifier(store.document), Glossary(store), pinned=pinned).assess(UNRELATED)
        return model.prompts[1]

    assert "remain enrolled" not in prompt_with(())
    assert "remain enrolled" in prompt_with(PinnedPolicies(store, ["GG.1503"]).passages())


def test_a_pinned_passage_is_not_shown_twice_when_search_finds_it_too(store, hospice):
    model = FakeModel(DraftClaims(("Hospice within 24 hours",)), Draft((DraftClaim(1),)))
    pinned = PinnedPolicies(store, ["GG.1503"]).passages()
    Assessor(KeywordRetriever(store), model, QuoteVerifier(store.document), Glossary(store), pinned=pinned).assess(REQUIREMENT)
    assert model.prompts[1].count("within 24 hours of the request") == 1


def test_a_pin_follows_the_policy_to_its_current_revision(store, library, hospice):
    pins = PinnedPolicies(store, ["GG.1503", "ZZ.999", "GG.1503"])
    assert pins.missing() == ["ZZ.999"]
    assert {p.document_id for p in pins.passages()} == {hospice.id}

    revised = policy("GG.1503", "II. POLICY\n\nA. Rewritten.", revised=date(2025, 1, 1))
    library.add(revised)
    assert {p.document_id for p in pins.passages()} == {revised.id}  # never the retired revision


def test_the_likely_policy_is_the_one_most_questions_turn_up(store, library, hospice):
    library.add(policy("AA.1000", "II. POLICY\n\nA. The plan keeps records of board meetings."))
    votes = likely_policies(["hospice election", "hospice within 24 hours", "board meetings"], KeywordRetriever(store))
    assert votes.most_common(1) == [(hospice.id, 2)]
