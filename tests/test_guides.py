"""Guides and letters: what is on file, what a new one is to them, and what a form asks of them. No model."""

from datetime import date

from readily.core.guides import Arrival, Ledger, Shelf, asked_in, header, source_of
from readily.core.sources import NOT_READ, TABLE, Extraction, SectionResult
from readily.domain import Citation, Document, Requirement

BODY = (
    "II. ENROLMENT\n\nThe MCP must assign a Lead Care Manager to every Member. The MCP shall complete an assessment within 30 days. "
    "Providers are required to keep records for ten years. The MCP may not delegate oversight. Background follows here."
)


def guide_document(edition: str = "January 2026", extra: str = "", name: str = "guide.pdf") -> Document:
    cover = f"1\nCALAIM ENHANCED CARE MANAGEMENT POLICY GUIDE\nUpdated {edition}"
    return Document(f"guide-{edition}-{len(extra)}", name, (cover, BODY + extra))


def obligation(document: Document, text: str, quote: str, label: str = "") -> Requirement:
    return Requirement(f"{document.id}:{text}", text, "plan", Citation(document.id, 2, quote), label=label)


def test_a_guides_title_edition_and_short_name_come_from_its_first_page():
    assert header(guide_document()) == ("CALAIM ENHANCED CARE MANAGEMENT POLICY GUIDE", "January 2026", "CALAIM ENHANCED CARE MANAGEMENT POLICY GUIDE")
    letter = Document("apl", "letter.pdf", ("DATE: March 4, 2025\nALL PLAN LETTER 25-008\nTO: ALL PLANS\nSUBJECT: HOSPICE SERVICES\nPURPOSE: To explain.",))
    assert header(letter) == ("APL 25-008: HOSPICE SERVICES", "March 4, 2025", "APL 25-008")
    assert header(Document("x", "notes on care.pdf", ("",)))[0] == "notes on care"


def test_a_new_file_is_new_held_or_looks_like_one_on_file(store):
    shelf = Shelf(store)
    first = guide_document("January 2025")
    assert shelf.arrival(first) == (Arrival.NEW, None)
    on_file = shelf.add(first, today=date(2026, 12, 8))
    assert shelf.arrival(first) == (Arrival.HELD, on_file)
    assert shelf.arrival(guide_document("January 2026", " The MCP must report quarterly.")) == (Arrival.LOOKS_LIKE, on_file)  # same title

    retitled = Document("other", "other.pdf", ("A DIFFERENT COVER", BODY))  # another title, the same sentences
    assert shelf.arrival(retitled) == (Arrival.LOOKS_LIKE, on_file)
    unrelated = Document("apl", "apl.pdf", ("ALL PLAN LETTER 25-008", "The MCP must cover hospice. The MCP shall pay claims within 30 days."))
    assert shelf.arrival(unrelated) == (Arrival.NEW, None)

    letter = shelf.add(unrelated)
    successor = Document("apl-26", "new.pdf", ("ALL PLAN LETTER 26-003 (Supersedes APL 25-008)", "The MCP must cover hospice and palliative care in every county."))
    assert shelf.arrival(successor) == (Arrival.LOOKS_LIKE, letter)  # the letter says which one it supersedes


def test_a_replaced_guide_is_kept_and_leaves_the_current_list(store):
    shelf = Shelf(store)
    old = shelf.add(guide_document("January 2025"))
    new = shelf.add(guide_document("January 2026", " The MCP must report quarterly."), replaces=old)
    assert shelf.current() == [new] and store.guide(old.document_id) == old
    assert shelf.replaced_by(old) == new and shelf.replaced_by(new) is None
    assert shelf.add(Document("bare", "bare.pdf", ("NO DATE HERE", BODY)), today=date(2026, 12, 8)).edition == "added 08 Dec 2026"


def test_new_since_the_last_edition_is_decided_by_the_sentence_alone(store):
    shelf = Shelf(store)
    old_document = guide_document("January 2025")
    new_document = guide_document("January 2026", " The MCP must report quarterly.")
    old, new = shelf.add(old_document), shelf.add(new_document, replaces=shelf.add(old_document))
    kept = obligation(new_document, "Assign a Lead Care Manager", "The MCP must assign a Lead Care Manager to every Member.")
    added = obligation(new_document, "Report quarterly", "The MCP must report quarterly.")
    extraction = Extraction((SectionResult("ENROLMENT", 2, False, (kept, added), None),))
    assert shelf.new_since(new, extraction) == {added.id}
    assert shelf.new_since(old, extraction) == frozenset()  # nothing was replaced, so nothing is "new since"

    before = obligation(old_document, "A Lead Care Manager is assigned", "The MCP must assign a Lead Care\nManager to every Member.")
    store.save_extraction(old_document.id, Extraction((SectionResult("ENROLMENT", 2, False, (before,), None),)))
    assert shelf.earlier(new, kept) == before and shelf.earlier(new, added) is None


def test_every_passage_is_in_exactly_one_pile():
    document = guide_document()
    found = obligation(document, "Assign a Lead Care Manager", "The MCP must assign a Lead Care Manager to every Member.")
    missed = Citation(document.id, 2, "The MCP may not delegate oversight.")
    extraction = Extraction(
        (
            SectionResult("ENROLMENT", 2, False, (found,), None),
            SectionResult("HISTORY", 3, False, (), "background only"),
            SectionResult("RATES", 4, False, (), TABLE),
            SectionResult("APPEALS", 5, False, (), f"{NOT_READ} (model down)"),
        ),
        unclaimed=(missed,),
    )
    ledger = Ledger.of(document, extraction)
    assert (ledger.with_obligations, ledger.with_none, ledger.tables, ledger.not_read) == (1, 1, 1, 1)
    assert ledger.with_obligations + ledger.with_none + ledger.tables + ledger.not_read == ledger.passages == 4
    assert ledger.obliging == 4 and ledger.unclaimed == 1 and ledger.yourself == 3


def test_a_form_question_finds_the_guide_page_it_cites_and_the_page_finds_the_question(store):
    shelf = Shelf(store)
    letter = shelf.add(Document("apl", "letter.pdf", ("ALL PLAN LETTER 25-008\nSUBJECT: HOSPICE\nPURPOSE", "The MCP must cover hospice.")))
    ecm = shelf.add(guide_document())
    form = Document("form", "form.pdf", ("",))
    q1 = Requirement("q1", "Does the P&P cover hospice?", "plan", Citation("form", 1, "q"), label="Q1", reference="APL 25 -008, pages 2-3")
    q2 = Requirement("q2", "Does the P&P name a manager?", "plan", Citation("form", 1, "q"), label="Q2", reference="CalAIM Enhanced Care Management Policy Guide, page 47")
    q3 = Requirement("q3", "Something else?", "plan", Citation("form", 1, "q"), label="Q3", reference="APL 99-001, page 1")
    guides = shelf.current()
    assert source_of(q1, guides) == Citation("apl", 2, "") and source_of(q2, guides) == Citation(ecm.document_id, 47, "")
    assert source_of(q3, guides) is None and source_of(Requirement("q4", "No reference?", "plan", Citation("form", 1, "q")), guides) is None
    questions = Extraction(tuple(SectionResult(q.label, 1, False, (q,), None) for q in (q1, q2, q3)))
    assert asked_in(letter, [(form, questions)]) == {2: [(form, q1)]}


def test_one_list_holds_every_obligation_on_the_plan_and_a_shared_sentence_once(store):
    shelf = Shelf(store)
    letter_document = Document("apl", "letter.pdf", ("ALL PLAN LETTER 25-008\nSUBJECT: CARE\nPURPOSE", "The MCP must assign a Lead Care\nManager to every Member. The MCP must cover hospice."))
    ecm_document = guide_document()
    letter, guide = shelf.add(letter_document), shelf.add(ecm_document)  # the Guide is newer, so it is first on the shelf

    shared = "The MCP must assign a Lead Care Manager to every Member."
    in_guide = obligation(ecm_document, "Assign a Lead Care Manager", shared, "p2·1")
    on_dhcs = Requirement("dhcs", "Publish rates", "DHCS", Citation(ecm_document.id, 2, "Providers are required to keep records for ten years."))
    store.save_extraction(ecm_document.id, Extraction((SectionResult("ENROLMENT", 2, True, (in_guide, on_dhcs), None),)))
    in_letter = obligation(letter_document, "Name a Lead Care Manager", "The MCP must assign a Lead Care\nManager to every Member.")
    hospice = obligation(letter_document, "Cover hospice", "The MCP must cover hospice.")
    store.save_extraction(letter_document.id, Extraction((SectionResult("", 2, False, (in_letter, hospice), None),)))

    listed = shelf.obligations()
    assert [(o.requirement.text, o.guide.short_name, [g.short_name for g in o.also], o.updated) for o in listed] == [
        ("Assign a Lead Care Manager", guide.short_name, ["APL 25-008"], True),  # once, from the Guide, naming the letter that says it too
        ("Cover hospice", "APL 25-008", [], False),
    ]
    assert Shelf(store).obligations() == listed and letter in listed[0].also
