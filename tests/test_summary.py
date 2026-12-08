"""What a review comes to, as rules about answers. No web request is made."""

from datetime import UTC, datetime

from readily.core.answers import Answer
from readily.core.sources import Extraction
from readily.core.summary import UNASSESSED, differs, rests_on_her_word, summarise
from readily.demo import FORM_ID, seed
from readily.domain import Citation, Decision, Verdict


def answers(store, decisions: dict[str, Decision]) -> list[Answer]:
    rows = []
    for requirement in store.extraction(FORM_ID, Extraction).requirements:
        found = store.finding(requirement.id)
        rows.append(Answer(requirement, found[0] if found else None, (decisions[requirement.id],) if requirement.id in decisions else ()))
    return rows


def decided(row: str, verdict: Verdict, evidence: Citation | None = None) -> Decision:
    return Decision(row, verdict, "", datetime.now(UTC), evidence)


def test_a_decision_needs_a_sentence_only_when_it_claims_more_than_the_tool_proved(store, library):
    seed(store, library)
    policy = library.current()[0]
    rows = {
        a.requirement.id: a
        for a in answers(
            store,
            {
                "demo-q1": decided("demo-q1", Verdict.MET),  # as the tool found
                "demo-q2": decided("demo-q2", Verdict.MET),  # the tool found part; she says all of it
                "demo-q3": decided("demo-q3", Verdict.MET, Citation(policy.id, 1, "a sentence")),  # more than the tool, with her sentence
                "demo-q4": decided("demo-q4", Verdict.NOT_FOUND),  # less than the tool
            },
        )
    }
    assert [differs(rows[f"demo-q{n}"]) for n in (1, 2, 3, 4, 5)] == [False, True, True, True, False]
    assert [rests_on_her_word(rows[f"demo-q{n}"]) for n in (1, 2, 3, 4, 5)] == [False, True, False, False, False]


def test_the_summary_counts_decisions_what_is_left_and_where_the_evidence_came_from(store, library):
    seed(store, library)
    summary = summarise(store, answers(store, {"demo-q1": decided("demo-q1", Verdict.MET), "demo-q2": decided("demo-q2", Verdict.PARTIAL), "demo-q3": decided("demo-q3", Verdict.NOT_FOUND)}))
    assert (summary.total, len(summary.decided), summary.undecided) == (5, 3, 2)
    assert summary.by_decision == {Verdict.MET: 1, Verdict.PARTIAL: 1, Verdict.NOT_FOUND: 1} and not summary.changed and not summary.on_her_word
    assert summary.left == {"conflict": 1, UNASSESSED: 1}  # by what the tool found, and one it never assessed
    assert [(document.policy.number, count) for document, count in summary.answered_by] == [("EX.100", 2)]  # once for each answer it carried
    assert ("update", "EX.100", 1) in summary.to_do and ("write", "", 1) in summary.to_do

    nothing = summarise(store, answers(store, {}))
    assert not nothing.decided and nothing.undecided == 5 and not nothing.to_do and not nothing.answered_by
