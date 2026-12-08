"""The decision model's uses. A fake rates sentences; the rules under test are what code does with the numbers."""

from conftest import FakeModel, policy

from readily.config import SETTINGS, DecisionChoice, Settings, WritingModel
from readily.core.assess import Assessor, Draft, DraftClaim, DraftClaims
from readily.core.decide import Chances, ClaimScorer, ConflictProbe, Cutoffs, DecisionError, Look, ModelDecisions, RankedRetriever, SecondLook, fit
from readily.core.ingest import sentences
from readily.core.search import Glossary, KeywordRetriever
from readily.core.tags import SentenceTagger, guide_sentences
from readily.core.verify import QuoteVerifier
from readily.domain import Citation, Claim, Finding, Requirement, Tags, Verdict
from readily.infra.codec import decode
from readily.infra.jev import JevModel
from readily.measure.evaluate import Outcome
from readily.measure.judge import DecisionJudge
from readily.wiring import decision_model, parts_from, writer

QUESTION = Requirement("req-1", "Does the P&P state hospice is provided on election, within 24 hours?", "plan", Citation("form", 1, "q"))
STAYS = "Members who elect hospice remain enrolled in the plan."


class Rater:
    """Rates a sentence by the words it holds, and counts how often it is asked."""

    name = "rater"

    def __init__(self, **chance_by_word: float):
        self._by_word, self.asked = chance_by_word, 0

    def chances(self, question, texts):
        self.asked += 1
        return [max((c for word, c in self._by_word.items() if word in text), default=0.0) for text in texts]

    def answers(self, text, questions):
        return [self.chances(question, [text])[0] for question in questions]


def test_a_passage_is_cut_into_sentences_in_its_own_words():
    text = "A. The plan shall provide hospice\nservices upon election. B. Members who elect hospice remain enrolled; see II.C. Short."
    assert sentences(text) == ["The plan shall provide hospice services upon election.", "Members who elect hospice remain enrolled; see II.C."]


def test_the_scorer_returns_the_policys_own_sentence_and_asks_only_once(store, hospice):
    rater = Rater(enrolled=0.9, election=0.4)
    scorer = ClaimScorer(rater, store)
    passages = store.passages_of(hospice.id)

    best = scorer.best("Members stay enrolled during hospice", passages)[0]
    assert best.chance == 0.9 and "remain enrolled" in best.sentence.quote
    assert QuoteVerifier(store.document).locate(best.sentence) is not None  # real by construction, and still checked

    scorer.best("Members stay enrolled during hospice", passages)
    assert rater.asked == 1  # the second time it is remembered


def second_look(store, rater, *replies, cutoffs=Cutoffs()):
    model = FakeModel(*replies)
    return SecondLook(ClaimScorer(rater, store), model, QuoteVerifier(store.document), cutoffs), model


def test_a_likely_sentence_is_put_to_the_model_alone_and_can_prove_the_claim(store, hospice):
    quote = Citation(hospice.id, 1, STAYS)
    look, model = second_look(store, Rater(enrolled=0.9), Look(quote, "It says so."))
    unproven = (Claim("Members stay enrolled during hospice", None),)

    (claim,) = look.review(QUESTION, unproven, store.passages_of(hospice.id))
    assert claim.evidence.quote == STAYS and claim.closest is None
    assert ">>> " + STAYS + " <<<" in model.prompts[0] and "The one point to judge" in model.prompts[0]


def test_a_second_look_can_only_prove_with_a_quote_that_is_on_the_page(store, hospice):
    invented = Citation(hospice.id, 1, "Members are guaranteed to stay enrolled forever and ever")
    look, _ = second_look(store, Rater(enrolled=0.9), Look(invented, "It says so."))
    (claim,) = look.review(QUESTION, (Claim("Members stay enrolled", None),), store.passages_of(hospice.id))
    assert claim.evidence is None and claim.closest.chance == 0.9  # kept for a person, not counted


def test_a_related_sentence_is_only_shown_and_an_unrelated_one_is_dropped(store, hospice):
    passages = store.passages_of(hospice.id)
    look, model = second_look(store, Rater(enrolled=0.5))
    (claim,) = look.review(QUESTION, (Claim("Members stay enrolled", None),), passages)
    assert claim.evidence is None and claim.closest.chance == 0.5 and model.prompts == []  # the model is not asked

    look, _ = second_look(store, Rater(enrolled=0.1))  # a different claim, so it is rated afresh and not remembered
    (claim,) = look.review(QUESTION, (Claim("Members are enrolled for life", None),), passages)
    assert claim.closest is None


def test_a_proven_claim_is_left_alone(store, hospice):
    proven = Claim("Provided on election", Citation(hospice.id, 1, "upon Member election"))
    look, model = second_look(store, Rater(election=0.99))
    assert look.review(QUESTION, (proven,), store.passages_of(hospice.id)) == (proven,) and model.prompts == []


def test_the_assessor_uses_a_second_look_and_the_verdict_rises_only_on_a_proven_quote(store, hospice):
    drafts = (DraftClaims(("Members stay enrolled during hospice",)), Draft((DraftClaim(1),)))
    look, _ = second_look(store, Rater(enrolled=0.9), Look(Citation(hospice.id, 1, STAYS), "It says so."))
    assessor = Assessor(KeywordRetriever(store), FakeModel(*drafts), QuoteVerifier(store.document), Glossary(store), reviewers=[look])
    finding = assessor.assess(QUESTION)
    assert finding.verdict is Verdict.MET and finding.produced_by.endswith("/ second look")

    plain = Assessor(KeywordRetriever(store), FakeModel(*drafts), QuoteVerifier(store.document), Glossary(store))
    assert plain.assess(QUESTION).verdict is Verdict.NOT_FOUND  # switched off, nothing changes


def test_the_stopgap_asks_in_batches_and_keeps_numbers_in_range():
    model = FakeModel(Chances((0.2, 1.4)), Chances((-0.1,)))
    assert ModelDecisions(model, batch=2).chances("Is it so?", ["one", "two", "three"]) == [0.2, 1.0, 0.0]
    assert "1. one\n2. two" in model.prompts[0]
    assert decode(Chances, {"values": [1, 0, 0.5]}).values == (1.0, 0.0, 0.5)  # JSON writes 1.0 as 1


def test_cutoffs_are_read_off_rated_sentences():
    rated = [(0.95, True), (0.9, True), (0.8, True), (0.7, False), (0.6, True), (0.4, False), (0.2, False)]
    assert fit(rated) == Cutoffs(likely=0.8, related=0.2)


# Jev, ranked search, the conflict check, tags and the independent judge


def test_jev_sends_one_text_with_named_yes_or_no_questions_and_reads_the_chances():
    sent = []

    def post(body):
        sent.append(body)
        return {"model": "jev-1.13", "answers": {"q0": {"type": "noul", "noul": 0.96}, "q1": {"type": "noul", "noul": 0.02}}, "usage": {"input_tokens": 120, "output_tokens": 12}}

    jev = JevModel("jev-latest", post=post)
    assert jev.answers("The plan shall respond within 24 hours.", ["Is it a commitment?", "Is it a definition?"]) == [0.96, 0.02]
    assert sent[0] == {
        "model": "jev-latest",
        "state": "The plan shall respond within 24 hours.",
        "questions": {"q0": {"type": "noul", "instructions": "Is it a commitment?"}, "q1": {"type": "noul", "instructions": "Is it a definition?"}},
    }
    assert jev.tokens == 120
    assert JevModel.URL == "https://api.typesafe.ai/v1/systemone"


def test_jev_rates_many_texts_in_order_and_refuses_a_reply_with_no_answer():
    by_text = {"one": 0.1, "two": 0.8, "three": 0.5}
    jev = JevModel("jev-latest", post=lambda body: {"answers": {"q0": {"noul": by_text[body["state"]]}}})
    assert jev.chances("Is it so?", ["one", "two", "three"]) == [0.1, 0.8, 0.5]

    broken = JevModel("jev-latest", post=lambda body: {"answers": {}})
    try:
        broken.answers("text", ["Is it so?"])
    except DecisionError as error:
        assert "no answer" in str(error)
    else:
        raise AssertionError("a reply with no answer was accepted")


def test_ranked_search_looks_wide_and_keeps_the_passages_with_the_likeliest_sentence(store, library, hospice):
    library.add(policy("AA.1000", "II. POLICY\n\nA. Hospice election forms are archived for ten years by the plan."))
    plain = KeywordRetriever(store)
    ranked = RankedRetriever(plain, ClaimScorer(Rater(archived=0.9, election=0.2), store))
    assert store.document(ranked.search("hospice election", 1)[0].document_id).policy.number == "AA.1000"
    assert len(ranked.search("hospice election", 5)) == len(plain.search("hospice election", 5))


def test_a_conflict_needs_a_number_in_the_claim_and_a_quote_on_the_page(store, hospice):
    passages = store.passages_of(hospice.id)
    real = Citation(hospice.id, 1, "within 24 hours of the request")

    def probe(*replies):
        model = FakeModel(*replies)
        return ConflictProbe(ClaimScorer(Rater(hours=0.9), store), model, QuoteVerifier(store.document)), model

    check, model = probe(Look(real, "24 hours is not 12 hours."))
    (claim,) = check.review(QUESTION, (Claim("Hospice is provided within 12 hours", None),), passages)
    assert claim.conflict.quote == "within 24 hours of the request" and ">>> " in model.prompts[0]

    check, model = probe()
    (claim,) = check.review(QUESTION, (Claim("Members stay enrolled", None),), passages)
    assert claim.conflict is None and model.prompts == []  # no number in the claim: nothing is asked

    check, _ = probe(Look(Citation(hospice.id, 1, "within 99 hours, a number that is nowhere"), "invented"))
    (claim,) = check.review(QUESTION, (Claim("Hospice is provided within 13 hours", None),), passages)
    assert claim.conflict is None


def test_sentences_are_tagged_once_and_a_sentence_that_commits_to_nothing_is_not_rated(store, hospice):
    passages = store.passages_of(hospice.id)
    tagger = SentenceTagger(Rater(shall=0.9, hours=0.8), store)
    first = tagger.tag(passages)
    assert first > 0 and tagger.tag(passages) == 0  # the second time nothing is new
    assert tagger.of("To clarify hospice benefit coverage.").commits == 0.0

    scorer = ClaimScorer(Rater(clarify=0.99, enrolled=0.5), store)
    best = scorer.best("hospice benefit coverage is clarified", passages)[0]
    assert "clarify" not in best.sentence.quote  # the background sentence was left out, though it would have won

    store.keep_tags("k", Tags(0.1, 0.2, 0.3))
    assert store.tags("k") == Tags(0.1, 0.2, 0.3)


def test_guide_sentences_are_rated_as_obligations_without_word_matching(store, hospice):
    rated = guide_sentences(store.passages_of(hospice.id), Rater(shall=0.9))
    assert any(g.is_plan_obligation and "shall provide" in g.where.quote for g in rated)
    assert not any(g.is_plan_obligation for g in rated if "remain enrolled" in g.where.quote)


def test_the_decision_judge_doubts_a_weak_quote_and_points_at_a_missed_sentence(store, hospice):
    passages = store.passages_of(hospice.id)
    proven = Citation(hospice.id, 1, "The plan shall provide hospice services upon Member election")

    def judged(rater, claims):  # each case words its claims differently: a rating is remembered by its wording
        judge = DecisionJudge(ClaimScorer(rater, store), QuoteVerifier(store.document), lambda finding: passages)
        return judge.judge(QUESTION, Finding("r", Verdict.PARTIAL, claims, ""))

    doubted = judged(Rater(election=0.05), (Claim("Provided on election", proven),))
    assert doubted.outcome == Outcome.TOO_GENEROUS and "Claim 1" in doubted.reason

    missed = judged(Rater(election=0.9, enrolled=0.95), (Claim("Hospice is provided on election", proven), Claim("Members keep their enrolment", None)))
    assert missed.outcome == Outcome.TOO_STRICT and "remain enrolled" in missed.missed.quote

    fine = judged(Rater(election=0.6, enrolled=0.3), (Claim("Hospice follows election", proven), Claim("Members keep their place", None)))
    assert fine.outcome == Outcome.AGREE


def test_the_parts_to_switch_on_are_named_and_checked():
    assert parts_from("second, rank") == ("second", "rank") and parts_from(None) == ()
    try:
        parts_from("second,magic")
    except ValueError as error:
        assert "magic" in str(error)
    else:
        raise AssertionError("an unknown part was accepted")


def test_the_models_are_named_in_one_place_and_keys_alone_come_from_the_environment(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    assert (SETTINGS.writer.name, SETTINGS.writer.effort, SETTINGS.decider.name) == ("claude-opus-5-5", "high", "jev-latest")
    assert writer().name == SETTINGS.writer.name

    other = Settings(writer=WritingModel(name="another-writer"), decider=DecisionChoice(name="jev-1.13"))
    monkeypatch.setenv("TYPESAFE_API_KEY", "test-key")
    assert decision_model(other).name == "jev-1.13"  # with a key, Jev, as the settings name it
    monkeypatch.delenv("TYPESAFE_API_KEY")
    assert decision_model(other).name == "decisions by another-writer"  # without one, the writing model stands in
