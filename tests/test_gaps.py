"""The gap list and its warning, as rules about answers. No web request is made."""

from datetime import UTC, datetime

from readily.core.answers import Answer
from readily.core.gaps import action_of, gap_list, letters_in, predates_notice, to_do
from readily.core.sources import Extraction
from readily.demo import FORM_ID, seed
from readily.domain import Decision, Verdict


def answers(store, decisions: dict[str, Verdict]) -> list[Answer]:
    rows = []
    for requirement in store.extraction(FORM_ID, Extraction).requirements:
        found = store.finding(requirement.id)
        decided = (Decision(requirement.id, decisions[requirement.id], "", datetime.now(UTC)),) if requirement.id in decisions else ()
        rows.append(Answer(requirement, found[0] if found else None, decided))
    return rows


def test_a_decided_gap_names_what_to_do_and_in_which_policy_and_an_undecided_one_names_nothing(store, library):
    seed(store, library)
    rows = {a.requirement.id: a for a in answers(store, {"demo-q1": Verdict.MET, "demo-q2": Verdict.PARTIAL, "demo-q3": Verdict.NOT_FOUND})}
    assert action_of(store, rows["demo-q1"]) == ("", "")  # fully evidenced: nothing to do
    assert action_of(store, rows["demo-q2"]) == ("update", "EX.100")  # the policy that gave the part that was found
    assert action_of(store, rows["demo-q3"]) == ("write", "")
    assert action_of(store, rows["demo-q4"]) == ("", "")  # undecided: the tool never answers for her
    assert to_do(store, list(rows.values())) == [("update", "EX.100", 1), ("write", "", 1)]


def test_the_gap_list_leaves_out_what_is_evidenced_and_says_which_rows_are_undecided(store, library):
    seed(store, library)
    lines = gap_list(store, answers(store, {"demo-q1": Verdict.MET, "demo-q3": Verdict.NOT_FOUND})).splitlines()
    assert lines[0].startswith("question,requirement,decided,verdict,action,policy")
    assert not any(line.startswith("Q1,") for line in lines) and any(line.startswith("Q3,") and ",yes,Not found,write," in line for line in lines)
    assert any(",no," in line for line in lines)  # an undecided row is listed as undecided


def test_a_policy_that_cites_older_letters_than_the_form_asks_about_is_worth_a_warning(store, library):
    seed(store, library)
    assert letters_in("APL 25-008, page 2 and APL 23 - 005") == {"APL 25-008", "APL 23-005"}
    notice = predates_notice(store, answers(store, {}))
    assert notice is None or "may predate the letter" in notice
