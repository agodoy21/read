"""A small invented library and review, so the pages can be tried with no files and no model.

Every name here is made up. The quotes are checked by the same verifier as real ones.
"""

from __future__ import annotations

from datetime import date

from readily.core.assess import settle
from readily.core.library import Library
from readily.core.sources import Extraction, SectionResult
from readily.core.verify import QuoteVerifier
from readily.domain import Citation, Claim, Document, Finding, PolicyHeader, Requirement
from readily.infra.store import Store

FORM_ID = "demo-form"
LETTER = "APL 99-001"

_HOSPICE = (
    "Policy: EX.100\nTitle: Hospice Coverage\n\n"
    "I. PURPOSE\n\n"
    "This policy describes how Example Health Plan covers hospice care for Members, as set out in APL 90-014.\n\n"
    "II. POLICY\n\n"
    "A. A Member who elects hospice care is entitled to two 90-day periods, followed by an unlimited number "
    "of 60-day periods.\n\n"
    "B. Example Health Plan shall respond to a hospice referral from a Hospice Provider within twenty-four (24) "
    "hours of receipt.\n",
    "III. PROCEDURE\n\n"
    "A. The Hospice Provider shall notify Example Health Plan of a Member's hospice election on the next business "
    "day, or no later than seven (7) calendar days after the election.\n\n"
    "B. Example Health Plan shall not require prior authorization for routine home care or continuous home care.\n",
)
_NOTICES = (
    "Policy: EX.200\nTitle: Member Notices\n\n"
    "I. PURPOSE\n\nThis policy sets out when Example Health Plan writes to Members.\n\n"
    "II. POLICY\n\n"
    "A. Example Health Plan shall send written notice to the Member within three (3) business days of any decision "
    "to deny or change a requested service.\n",
)
_QUESTIONS = (
    "Does the P&P state that a Member who elects hospice is entitled to two 90-day periods followed by an "
    "unlimited number of 60-day periods?",
    "Does the P&P state that the plan will respond to hospice referrals within 24 hours from in-Network Providers?",
    "Does the P&P state that Members remain enrolled in the plan while receiving hospice care?",
    "Does the P&P state that the Hospice Provider must notify the plan of a hospice election by the next business day?",
    "Does the P&P state that written notice is sent to the Member within three business days of a denial?",
)


def seed(store: Store, library: Library) -> Document:
    """Load the invented policies and one review with four findings and one row left unassessed."""
    hospice = _policy("EX.100", "Hospice Coverage", _HOSPICE)
    library.add(hospice)
    library.add(_policy("EX.200", "Member Notices", _NOTICES))

    form = Document(FORM_ID, f"Demo hospice form ({LETTER})", ("\n\n".join(_QUESTIONS),))
    requirements = tuple(
        Requirement(f"demo-q{n}", text, "plan", Citation(form.id, 1, text), label=f"Q{n}", reference=f"{LETTER}, page 2")
        for n, text in enumerate(_QUESTIONS, start=1)
    )
    store.save_document(form)
    store.save_extraction(form.id, Extraction((SectionResult("Questions", 1, False, requirements, None),)))

    real = QuoteVerifier(store.document).locate
    periods = real(Citation(hospice.id, 1, "is entitled to two 90-day periods, followed by an unlimited number of 60-day periods"))
    within_24 = real(Citation(hospice.id, 1, "shall respond to a hospice referral from a Hospice Provider within twenty-four (24) hours"))
    seven_days = real(Citation(hospice.id, 2, "or no later than seven (7) calendar days after the election"))
    assert periods and within_24 and seven_days, "a demo quote is not on its page"
    closest = (Citation(hospice.id, 1, _HOSPICE[0][-330:]),)

    q1, q2, q3, q4, _ = requirements
    for finding in (
        _finding(q1, [Claim("Two 90-day periods", periods), Claim("Then an unlimited number of 60-day periods", periods)],
                 "The policy states both parts in one sentence."),
        _finding(q2, [Claim("Responds to hospice referrals within 24 hours", within_24), Claim("From in-Network Providers", None)],
                 "The 24 hours are stated. The policy says Hospice Provider and never in-Network Provider.",
                 near=closest, terms=('Is "Hospice Provider" the same as "in-Network Provider"?',)),
        _finding(q3, [Claim("Members stay enrolled while receiving hospice care", None)],
                 "No passage says what happens to enrolment during hospice care.", near=closest),
        _finding(q4, [Claim("The Hospice Provider notifies the plan by the next business day", None, seven_days)],
                 "The policy allows up to seven calendar days, which is looser than the next business day."),
    ):
        store.save_finding(finding, library.state())
    return form


def _policy(number: str, title: str, pages: tuple[str, ...]) -> Document:
    header = PolicyHeader(number, title, frozenset({"Medi-Cal"}), date(2024, 9, 1))
    return Document(id=f"demo-{number}", name=f"{number}.pdf", pages=pages, policy=header)


def _finding(requirement: Requirement, claims: list[Claim], rationale: str, near=(), terms=()) -> Finding:
    return Finding(requirement.id, settle(claims), tuple(claims), rationale, near, terms, "demo data, no model")
