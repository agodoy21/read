"""What her decisions ask of the policy owners: the gap list, its summary by policy, and one warning worth giving first.

These are rules about answers, not about pages, so they are tested without a web request.
"""

from __future__ import annotations

import csv
import io
import re
from collections import Counter
from collections.abc import Sequence

from readily.core.answers import Answer, cite
from readily.domain import Verdict
from readily.infra.store import Store

# What a decided row asks of the policy owners, in Alex's words: flag what needs to be written or updated.
ACTIONS = {Verdict.NOT_FOUND: "write", Verdict.PARTIAL: "update", Verdict.CONFLICT: "fix"}
_LETTER = re.compile(r"APL\s*(\d{2})\s*-\s*(\d{3})")


def letters_in(text: str) -> set[str]:
    return {f"APL {year}-{number}" for year, number in _LETTER.findall(text)}


def predates_notice(store: Store, answers: Sequence[Answer]) -> str | None:
    """A warning when the policy most quoted does not cite the letter the form is about."""
    asked = Counter(letter for r in answers for letter in letters_in(r.requirement.reference))
    quoted = Counter(d for r in answers if r.finding for d in r.finding.cited_documents)
    if not asked or not quoted:
        return None
    letter = asked.most_common(1)[0][0]
    policy = store.document(quoted.most_common(1)[0][0])
    cited = set().union(*(letters_in(page) for page in policy.pages)) if policy else set()
    if not cited or letter in cited:
        return None
    name = policy.policy.number if policy.policy else policy.name
    return f"{name} cites {', '.join(sorted(cited))} and not {letter}. It may predate the letter, so expect gaps."


def action_of(store: Store, answer: Answer) -> tuple[str, str]:
    """What a decided row asks of the policy owners, and of which policy: ("update", "GG.1503").

    Not found is something to write; partly found, something to update in the policy that gave the
    evidence; a conflict, something to fix in the policy that contradicts. Nothing for an undecided answer.
    """
    if not answer.decided or answer.verdict is Verdict.MET:
        return "", ""
    action = ACTIONS[answer.verdict]
    claims = answer.finding.claims if answer.finding and action != "write" else ()
    cited = Counter(c.document_id for claim in claims for c in ((claim.conflict or claim.evidence) if action == "fix" else claim.evidence,) if c)
    document = store.document(cited.most_common(1)[0][0]) if cited else None
    return action, (document.policy.number if document and document.policy else "")


def to_do(store: Store, answers: Sequence[Answer]) -> list[tuple[str, str, int]]:
    """The flag list summed up: (action, policy, how many rows), updates first, then fixes, then what to write."""
    counts = Counter(action_of(store, answer) for answer in answers)
    order = {"update": 0, "fix": 1, "write": 2}
    return sorted(((action, policy, count) for (action, policy), count in counts.items() if action), key=lambda item: (order[item[0]], -item[2], item[1]))


def gap_list(store: Store, answers: Sequence[Answer]) -> str:
    """Every decided row that is not fully evidenced, one line per claim. Undecided rows are listed as such."""
    out = io.StringIO()
    sheet = csv.writer(out)
    sheet.writerow(["question", "requirement", "decided", "verdict", "action", "policy", "claim", "claim state", "source", "quote", "note"])
    for answer in answers:
        if answer.decided and answer.verdict is Verdict.MET:
            continue
        note = answer.decisions[-1].note if answer.decided else ""
        head = [answer.requirement.label, answer.requirement.text, "yes" if answer.decided else "no", answer.status, *action_of(store, answer)]
        for claim in answer.finding.claims if answer.finding else ():
            proof = claim.evidence or claim.conflict
            state = "found" if claim.evidence else "conflict" if claim.conflict else "not found"
            sheet.writerow([*head, claim.text, state, cite(store, proof) if proof else "", proof.quote if proof else "", note])
        if not answer.finding:
            sheet.writerow([*head, "", "", "", "", note])
    return out.getvalue()
