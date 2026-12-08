"""Where to look by hand: the searches worth trying first for one row.

When the tool finds nothing, the answer may still be in a policy, in other words or two pages on. These
are the searches a careful reader would try, in the order she would try them. They are built from the
row itself and what the tool already saw. No model is asked.

    each claim not yet proven    its own words, without the words every question has
    its number or deadline       the amount and the subject, among sentences that carry a number
    the policies already quoted  the same words, inside the policy that gave part of the answer
    the policy's own terms       the equivalents she has confirmed for the regulator's terms
    the whole question           the broadest search, last
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from readily.core.search import search_words
from readily.domain import Finding, Requirement
from readily.infra.store import Store

MOST_WORDS = 8  # a search with more words than this finds everything
MOST_POLICIES = 3
# Words in nearly every question and nearly every policy sentence. Searching for them finds nothing in particular.
_EVERYWHERE = frozenset(
    "mcp mcps plan plans policy policies member members clarify clarifies detail details ensure ensures describe describes "
    "address addresses specify specifies include includes including required requires require "
    "how after before while during also both each such other within without into over per via".split()
)
_COUNTS = "one two three four five six seven eight nine ten twelve fourteen fifteen twenty thirty forty sixty seventy ninety"
_AMOUNT = re.compile(
    rf"\b(?:(?P<digits>\d+)|(?P<word>(?:{'|'.join(_COUNTS.split())})(?:-[a-z]+)?)(?:\s*\((?P<bracketed>\d+)\))?|(?P<next>next))"
    r"\s+(?P<kind>(?:calendar|business|working)\s+)?(?P<unit>hour|day|week|month|year)s?\b",
    re.I,
)


@dataclass(frozen=True)
class Lead:
    """One search to try: what it is, the words, and anything that narrows it."""

    label: str  # "Claim 2, not found"
    query: str
    policy: str = ""  # a policy number: look only there
    measured: bool = False  # only sentences that carry a number or a deadline


def key_words(text: str, most: int = MOST_WORDS) -> str:
    """The words of a claim that are worth searching for."""
    return " ".join([word for word in search_words(text) if word not in _EVERYWHERE][:most])


def amounts_in(text: str) -> list[str]:
    """Each count of time a text turns on, as a policy would write it: "24 hours", "5 business days", "next business day"."""
    found = []
    for match in _AMOUNT.finditer(text):
        count = match["digits"] or match["bracketed"] or match["word"] or match["next"]
        single = count.lower() in ("1", "one", "next")
        found.append(f"{count.lower()} {(match['kind'] or '').lower()}{match['unit'].lower()}{'' if single else 's'}")
    return list(dict.fromkeys(found))


def leads_for(requirement: Requirement, finding: Finding | None, store: Store) -> list[Lead]:
    claims = [(number, claim) for number, claim in enumerate(finding.claims if finding else (), start=1)]
    open_claims = [(number, claim) for number, claim in claims if not claim.evidence]
    subject = key_words(open_claims[0][1].text if open_claims else requirement.text)
    leads = [Lead(f"Claim {number}, {'conflict' if claim.conflict else 'not found'}", key_words(claim.text)) for number, claim in open_claims]

    for text in [claim.text for _, claim in open_claims] or [requirement.text]:
        leads += [Lead(f"The deadline: {amount}", f"{amount} {key_words(text, 4)}", measured=True) for amount in amounts_in(text)]

    quoted = [c.document_id for _, claim in claims for c in (claim.evidence, claim.conflict, claim.closest.sentence if claim.closest else None) if c]
    quoted += [c.document_id for c in finding.near_misses] if finding else []
    for document_id in list(dict.fromkeys(quoted))[:MOST_POLICIES]:
        document = store.document(document_id)
        if document and document.policy:
            leads.append(Lead(f"Only in {document.policy.number}, where the tool found something", subject, policy=document.policy.number))

    asked = requirement.text.lower()
    known = list(dict.fromkeys(equivalent for term, equivalent in store.terms() if term in asked))
    if known:
        leads.append(Lead("In the policy's own terms", " ".join([*known, *subject.split()[:4]])))

    leads.append(Lead("The whole question", key_words(requirement.text, 12)))
    return [lead for lead in dict.fromkeys(leads) if lead.query]  # the same search is offered once
