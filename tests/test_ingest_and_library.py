from datetime import date

from conftest import HOSPICE_PAGE, policy

from readily.core.ingest import Sectioner, read_policy_header
from readily.core.library import Added
from readily.core.search import KeywordRetriever
from readily.domain import Document

LABELLED = """Page 1 of 18

Policy: GG.1503
Title: CalOptima Health Hospice
Coverage, Notification and
Validation Requirements
Department: Medical Management

Effective Date: 06/01/2001
Revised Date: 09/01/2024

Applicable to: ☒ Medi-Cal
☒ OneCare
☐ PACE
☐ Administrative

I. PURPOSE
"""


def test_reads_a_labelled_header():
    header = read_policy_header("GG.1503.pdf", (LABELLED,))
    assert header.number == "GG.1503"
    assert header.title == "CalOptima Health Hospice Coverage, Notification and Validation Requirements"
    assert header.programs == {"Medi-Cal", "OneCare"}
    assert header.revised == date(2024, 9, 1)


def test_falls_back_to_the_running_header_when_page_one_has_no_labels():
    pages = ("Page 1 of 6\n\nI. PURPOSE\n", "Page 2 of 6 CMC.3001: Payment Arrangements Revised: 05/01/2024\ntext")
    header = read_policy_header("CMC.3001.pdf", pages)
    assert (header.number, header.title, header.revised) == ("CMC.3001", "Payment Arrangements", date(2024, 5, 1))
    assert header.programs == frozenset()


def test_uses_the_effective_date_when_never_revised():
    header = read_policy_header("x.pdf", ("Policy: GG.1668\nTitle: T\nDepartment: D\nEffective Date: 12/05/2024\n",))
    assert header.revised == date(2024, 12, 5)


def test_a_document_without_a_policy_number_is_not_a_policy():
    assert read_policy_header("ECM Policy Guidelines.pdf", ("CALAIM ENHANCED CARE MANAGEMENT POLICY GUIDE",)) is None


def test_sections_on_headings_and_keeps_only_what_is_asked_for():
    document = Document("d", "d.pdf", (HOSPICE_PAGE,))
    passages = Sectioner(keep=("PURPOSE", "POLICY")).passages(document)
    assert [p.section for p in passages] == ["PURPOSE", "POLICY"]
    assert "GLOSSARY" not in " ".join(p.text for p in passages)
    assert "never be judged" not in " ".join(p.text for p in passages)


def test_removes_the_running_header_and_keeps_the_page_number():
    second = "Page 2 of 2 GG.1503: Hospice Coverage Revised: 09/01/2024\n\nC. Notices are sent in writing."
    document = Document("d", "d.pdf", ("Page 1 of 2\n\nII. POLICY\n\nA. First.", second))
    last = Sectioner(keep=("POLICY",)).passages(document)[-1]
    assert (last.page, last.text) == (2, "C. Notices are sent in writing.")


def test_cuts_long_sections_at_paragraph_breaks():
    text = "I. POLICY\n\n" + "\n\n".join(f"Paragraph {n} " + "word " * 30 for n in range(10))
    passages = Sectioner(max_chars=400).passages(Document("d", "d.pdf", (text,)))
    assert len(passages) > 1 and all(len(p.text) <= 400 for p in passages)
    assert all(p.text.startswith("Paragraph") for p in passages)


def test_first_revision_is_new_and_same_bytes_are_unchanged(library, hospice):
    assert library.add(hospice) == Added.UNCHANGED
    assert [p.id for p in library.current()] == [hospice.id]


def test_a_newer_revision_takes_over_and_the_old_one_leaves_search(library, store, hospice):
    newer = policy("GG.1503", "II. POLICY\n\nHospice requests are answered within 48 hours.", revised=date(2025, 3, 1))
    assert library.add(newer) == Added.REVISION
    assert [p.id for p in library.current()] == [newer.id]
    found = KeywordRetriever(store).search("hospice request hours", limit=10)
    assert found and {p.document_id for p in found} == {newer.id}
    assert store.document(hospice.id) is not None, "the old revision is kept for past citations"
    assert not library.is_current(hospice.id)


def test_an_older_revision_is_kept_but_never_searched(library, store, hospice):
    older = policy("GG.1503", "II. POLICY\n\nHospice requests are answered within 72 hours.", revised=date(2020, 1, 1))
    assert library.add(older) == Added.OLDER
    assert [p.id for p in library.current()] == [hospice.id]
    assert {p.document_id for p in KeywordRetriever(store).search("hospice hours", limit=10)} == {hospice.id}


def test_state_changes_only_when_the_current_set_changes(library, hospice):
    before = library.state()
    library.add(hospice)
    assert library.state() == before
    library.add(policy("GG.1550", "II. POLICY\n\nSomething else entirely."))
    assert library.state() != before


def test_search_leaves_out_policies_for_other_programs(library, store, hospice):
    library.add(policy("MA.6113", "II. POLICY\n\nHospice election under Medicare.", programs=("OneCare",)))
    library.add(policy("CMC.3001", "II. POLICY\n\nHospice election, program not stated.", programs=()))
    numbers = {store.document(p.document_id).policy.number for p in KeywordRetriever(store).search("hospice election", 10)}
    assert numbers == {"GG.1503", "CMC.3001"}


def test_removes_a_running_header_whose_title_wraps_over_lines():
    second = (
        " \nPage 2 of  7 GG.1829: Community Based Adult Services (CBAS)  \nDischarge Notification Process \n"
        "Revised: 10/01/2024 \n \n7. Member is no longer eligible."
    )
    document = Document("d", "d.pdf", ("II. POLICY\n\nA. First.", second))
    assert Sectioner().passages(document)[-1].text == "7. Member is no longer eligible."


def test_removes_a_bare_page_number_from_the_top_of_a_guide_page():
    document = Document("d", "d.pdf", ("10 \nIV. ECM POPULATIONS OF FOCUS\n(Updated January 2026)\nMembers must be enrolled.",))
    (passage,) = Sectioner().passages(document)
    assert (passage.section, passage.text) == ("ECM POPULATIONS OF FOCUS", "(Updated January 2026)\nMembers must be enrolled.")
