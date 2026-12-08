"""A policy file read into its commitments: its sentences, one by one, exactly as written.

A Guide is read into obligations; this is the same step for the plan's own policies, so that what
DHCS requires and what the plan says meet at the same grain: one sentence that asks, one that answers.
The sentence is never reworded, so a commitment can always be quoted and found on its page.

Code only. Nothing here asks a model.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable, Sequence

from readily.core.decide import MEASURE
from readily.core.ingest import sentences
from readily.core.verify import squash
from readily.domain import Binds, Citation, Commitment, Finding, Passage

_MUST = re.compile(r"\b(must|shall|required to|may not|(?:is|are) responsible for|will)\b", re.I)
_MAY = re.compile(r"\bmay\b(?! not)", re.I)
FEWEST_WORDS = 6  # shorter than this is a heading or a list label, not a sentence that says something


def binds(sentence: str) -> Binds:
    """How a sentence binds, by its own words. "May not" is a duty, so it is asked first."""
    return Binds.MUST if _MUST.search(sentence) else Binds.MAY if _MAY.search(sentence) else Binds.STATES


def commitments_of(passages: Iterable[Passage]) -> list[Commitment]:
    """The searched passages of one policy revision as its commitments, in reading order, each sentence once."""
    found: dict[str, Commitment] = {}
    for passage in passages:
        for sentence in sentences(passage.text):
            if len(sentence.split()) < FEWEST_WORDS:
                continue
            key = hashlib.sha256(f"{passage.document_id}:{squash(sentence)}".encode()).hexdigest()[:16]
            found.setdefault(key, Commitment(key, passage.document_id, passage.page, passage.section, sentence, binds(sentence), bool(MEASURE.search(sentence))))
    return list(found.values())


def quoted_by(commitments: Sequence[Commitment], citation: Citation | None) -> list[Commitment]:
    """The commitments a quote rests on: those it lies inside, or that lie inside it. Layout is ignored."""
    if citation is None:
        return []
    quote = squash(citation.quote)
    same = (c for c in commitments if c.document_id == citation.document_id)
    return [c for c in same if quote and (quote in (text := squash(c.text)) or text in quote)]


def relied_on(commitments: Sequence[Commitment], findings: Iterable[Finding]) -> dict[str, list[Finding]]:
    """For each commitment that is doing work, the findings whose evidence or conflict quotes it."""
    resting: dict[str, list[Finding]] = {}
    for finding in findings:
        for claim in finding.claims:
            for commitment in (*quoted_by(commitments, claim.evidence), *quoted_by(commitments, claim.conflict)):
                if finding not in resting.setdefault(commitment.id, []):
                    resting[commitment.id].append(finding)
    return resting


def changed(old: Sequence[Commitment], new: Sequence[Commitment]) -> tuple[list[Commitment], list[Commitment]]:
    """(removed, added) between two revisions of a policy, by the sentence alone. A reworded sentence is both."""
    before, after = {squash(c.text) for c in old}, {squash(c.text) for c in new}
    return [c for c in old if squash(c.text) not in after], [c for c in new if squash(c.text) not in before]


def by_coverage(commitments: Sequence[Commitment], query: str) -> list[Commitment]:
    """Search results put in the order she expects: the sentences holding most of her words first.

    Full-text ranking alone favours a short sentence with one rare word. This keeps that ranking
    within each group, and puts the groups in order of how many of her words they hold.
    """
    words = {word[:6] for word in re.findall(r"[a-z0-9]+", query.lower()) if len(word) > 2 or word.isdigit()}

    def held(commitment: Commitment) -> int:
        text = commitment.text.lower()
        return sum(word in text for word in words)

    return sorted(commitments, key=held, reverse=True)  # a stable sort: the full-text order holds within a group
