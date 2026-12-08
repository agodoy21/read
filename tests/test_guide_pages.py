"""The Guide pages, driven with small real PDFs and a reader that needs no model."""

import time
from urllib.parse import unquote

import pytest
from conftest import tiny_pdf
from fastapi.testclient import TestClient

from readily.core.guides import Shelf
from readily.core.ingest import Sectioner
from readily.core.model import ModelError
from readily.core.sources import DraftSection, Extraction, GuideExtractor, SectionResult, obliging
from readily.core.verify import QuoteVerifier
from readily.demo import FORM_ID, seed
from readily.domain import Citation, Document, Requirement
from readily.web.app import create_app

STEPS = " ".join(f"The MCP must complete step {n} within {n} days." for n in range(1, 9))
BODY = (
    f"II. ENROLMENT\n(Updated January 2025)\nThe MCP must assign a Lead Care Manager to every Member. {STEPS}\n"
    "DHCS must publish the rates each year. The MCP shall keep a record of every referral.\n"
    "III. HISTORY\nThe programme began in 2022 and has grown since then in every county of the state."
)


def guide_pdf(edition: str = "January 2025", extra: str = "") -> bytes:
    return tiny_pdf(f"CALAIM ENHANCED CARE MANAGEMENT POLICY GUIDE\nUpdated {edition}", BODY + extra)


class SentenceReader:
    """Stands in for the model: every obliging sentence is one obligation, on whoever the sentence names."""

    total = done = 0

    def again(self, document: Document, earlier: Extraction) -> Extraction:
        return self.requirements(document)

    def requirements(self, document: Document) -> Extraction:
        sections = []
        for index, passage in enumerate(Sectioner().passages(document)):
            found = tuple(
                Requirement(f"{document.id[:8]}-{index}-{n}", sentence, "DHCS" if sentence.startswith("DHCS") else "plan",
                            Citation(document.id, passage.page, sentence), label=f"p{passage.page}·{n}")
                for n, sentence in enumerate(obliging(passage.text), start=1)
            )
            sections.append(SectionResult(passage.section, passage.page, "(Updated" in passage.text, found, None if found else "background only"))
        return Extraction(tuple(sections))


class RecordingReview:
    """Notes which rows it was asked to assess. It finds nothing."""

    def __init__(self):
        self.asked = []

    def finding_for(self, requirement):
        self.asked.append(requirement.label)


@pytest.fixture
def review():
    return RecordingReview()


@pytest.fixture
def client(store, library, tmp_path, review) -> TestClient:
    seed(store, library)
    return TestClient(create_app(store, data=tmp_path, review=lambda document_id: review, reader=SentenceReader), follow_redirects=False)


def upload(client: TestClient, name: str, body: bytes) -> str:
    return unquote(client.post("/guides", files={"file": (name, body, "application/pdf")}).headers["location"])


def read(client: TestClient, where: str) -> str:
    """Press Read, wait for the reading, and return the Guide page."""
    client.post(f"{where}/read")
    for _ in range(100):
        page = client.get(where).text
        if "Every passage is accounted for" in page:
            return page
        time.sleep(0.02)
    raise AssertionError("the guide was never read")


def test_a_guide_is_added_unread_and_is_not_a_review(client, store, tmp_path):
    reviews = len(store.reviews())
    where = upload(client, "ecm.pdf", guide_pdf())
    assert where.startswith("/guides/") and (tmp_path / "guides" / "ecm.pdf").exists()
    page = client.get(where).text
    assert "CALAIM ENHANCED CARE MANAGEMENT POLICY GUIDE" in page and "January 2025" in page
    assert "Not read yet" in page and "Nothing has been sent to a model yet" in page
    listed = client.get("/guides").text
    assert "not read yet" in listed and "1 loaded" in client.get("/").text
    assert f'data-reading="{where}/reading"' in listed  # the list asks each Guide whether it is being read
    read(client, where)
    assert len(store.reviews()) == reviews  # read into obligations, and still not under "Your reviews"
    assert upload(client, "ecm.pdf", guide_pdf()) == where  # the same bytes open the same Guide


def test_what_is_not_a_guide_is_refused_with_the_reason(client, tmp_path):
    form = tuple(f"{n}. Does the P&P state that step {n} is done by the plan?\n(Reference: APL 25-008, page {n})\n" for n in range(1, 5))
    policy = "Policy: GG.1503\nTitle: Hospice\nDepartment: Medical\n" + "The plan shall provide hospice. " * 12
    assert upload(client, "form.pdf", tiny_pdf(*form)) == "/guides?refused=form.pdf: This is a Submission Review Form. Start a review with it instead."
    assert upload(client, "GG.1503.pdf", tiny_pdf(policy)) == "/guides?refused=GG.1503.pdf: This is policy GG.1503. Add it under Policies instead."
    assert upload(client, "memo.pdf", tiny_pdf("Lunch is at noon on Friday. " * 12)).startswith("/guides?refused=memo.pdf: This does not read as a Guide")
    assert not (tmp_path / "guides").exists()


def test_the_guide_page_keeps_each_passage_beside_what_was_read_from_it(client):
    where = upload(client, "ecm.pdf", guide_pdf())
    page = read(client, where)
    assert "3 passages: 1 hold obligations, 2 hold none and say why" in page  # the cover, the section with obligations, the history
    assert "11 sentences say must, shall or required: 11 are inside an obligation, 0 are not" in page
    assert "11 obligations read from this passage" in page and "Show the paragraph" in page
    assert "<mark>The MCP must complete step 1 within 1 days.</mark>" in page
    assert "p2·1" in page and '<p class="requirement">DHCS must publish' not in page  # on the plan is the default

    assert 'class="search" data-swap data-region="search"' in page and 'class="split" data-region="list" data-list' in page
    assert 'href="?filter=measured" data-swap' in page  # filters, sections and search change the list in place

    everyone = client.get(f"{where}?filter=everyone").text
    assert '<p class="requirement">DHCS must publish the rates each year.</p>' in everyone
    found = client.get(f"{where}?filter=plan&q=record+referral").text
    assert "1 obligation shown" in found and "keep a record of every referral" in found and found.count('<p class="requirement">') == 1
    measured = client.get(f"{where}?filter=measured").text
    assert "9 obligations shown" in measured  # the eight steps, and the first sentence, which carries the "(Updated January 2025)" line
    nothing = client.get(f"{where}?filter=nothing").text
    assert "background only" in nothing and "History" in nothing


def test_a_newer_edition_is_asked_about_once_and_shows_what_is_new(client, store):
    old = upload(client, "ecm-2025.pdf", guide_pdf())
    read(client, old)
    asked = upload(client, "ecm-2026.pdf", guide_pdf("January 2026", " The MCP must report to DHCS every quarter."))
    assert "/arrival?like=" in asked
    question = client.get(asked).text
    assert "Does this replace the one you have?" in question and "January 2025" in question and "Yes, it replaces it" in question
    assert len(Shelf(store).current()) == 1  # not on the shelf until she answers

    new = client.post(asked.split("?")[0], data={"like": asked.split("like=")[1], "answer": "replace"}).headers["location"]
    listed = client.get("/guides").text
    assert "January 2026" in listed and "1 replaced edition is kept and not listed" in listed and ">January 2025<" not in listed
    assert "Replaced by January 2026" in client.get("/guides?replaced=1").text
    assert "This edition was replaced by" in client.get(old).text

    page = read(client, new)
    assert "replaces the" in page and "New since last edition <b>1</b>" in page
    only_new = client.get(f"{new}?filter=new").text
    assert "report to DHCS every quarter" in only_new and "1 obligation shown" in only_new


def test_a_guide_is_checked_through_the_review_page_and_she_chooses_how_much(client, review):
    where = upload(client, "ecm.pdf", guide_pdf())
    read(client, where)
    document_id = where.rsplit("/", 1)[1]
    choice = client.get(f"/reviews/{document_id}/pins").text
    assert "How much of the Guide to check" in choice and "with a number or deadline" in choice and "everything on the plan" in choice
    assert "questions read from" not in choice  # that block is for forms

    client.post(f"/reviews/{document_id}/pins", data={"scope": "measured"})
    for _ in range(100):
        if len(review.asked) == 9:
            break
        time.sleep(0.02)
    assert sorted(review.asked) == [f"p2·{n}" for n in range(1, 10)]  # the nine that state a number, and no others

    rows = client.get(f"/reviews/{document_id}?filter=all").text
    assert "p2·1" in rows and "p2·11" in rows and "p2·10" not in rows  # p2·10 falls on DHCS, so it is not her row
    assert "check against policies" in rows and "The MCP must assign a Lead Care Manager" in rows


def test_a_form_question_is_traced_to_the_guide_page_it_cites(client, store):
    asks = client.get(f"/reviews/{FORM_ID}?filter=all&row=demo-q1").text
    assert "Asks about:" in asks and "This source is not loaded" in asks

    letter = Document("apl-99", "apl.pdf", ("ALL PLAN LETTER 99-001\nSUBJECT: HOSPICE\nPURPOSE", "The MCP must cover hospice for every Member who elects it."))
    Shelf(store).add(letter)
    obligation = Requirement("apl-99-1", "Cover hospice", "plan", Citation("apl-99", 2, "The MCP must cover hospice for every Member who elects it."), label="p2·1")
    store.save_extraction("apl-99", Extraction((SectionResult("", 2, False, (obligation,), None),)))

    asks = client.get(f"/reviews/{FORM_ID}?filter=all&row=demo-q1").text
    assert "1 obligation was read from this page" in asks and "p2·1" in asks and "This source is not loaded" not in asks
    back = client.get("/guides/apl-99?filter=everyone").text
    assert "Asked in:" in back and "Q1" in back and "Q5" in back


def test_the_export_says_what_to_write_and_what_to_update_by_policy(client):
    client.post(f"/reviews/{FORM_ID}/rows/demo-q2/decision", data={"verdict": "partial"})
    client.post(f"/reviews/{FORM_ID}/rows/demo-q3/decision", data={"verdict": "not_found"})
    page = client.get(f"/reviews/{FORM_ID}/export").text
    assert "What needs to be written or updated" in page and "To update" in page and "EX.100" in page
    assert "To write" in page and "no policy covers this" in page
    lines = client.get(f"/reviews/{FORM_ID}/export.csv").text.splitlines()
    assert lines[0].startswith("question,requirement,decided,verdict,action,policy,")
    assert any(line.startswith("Q2,") and ",update,EX.100," in line for line in lines)
    assert any(line.startswith("Q3,") and ",write,," in line for line in lines)


class UnsteadyModel:
    """A writing model that fails on any passage holding one of its `down` words, and finds nothing in the rest."""

    name = "unsteady"

    def __init__(self, *down: str):
        self.down = set(down)
        self.asked = 0

    def ask(self, prompt, answer):
        self.asked += 1
        if any(word in prompt for word in self.down):
            raise ModelError("the API returned 400: usage limit reached")
        return DraftSection((), "nothing here obliges anyone")


def client_with(store, library, tmp_path, model) -> TestClient:
    seed(store, library)
    reader = lambda: GuideExtractor(model, Sectioner(), QuoteVerifier(store.document))  # noqa: E731
    return TestClient(create_app(store, data=tmp_path, review=lambda document_id: None, reader=reader), follow_redirects=False)


def settled(client: TestClient, where: str) -> str:
    """Press Read, wait for the reading to end, and return the Guide page."""
    client.post(f"{where}/read")
    for _ in range(100):
        if not client.get(f"{where}/reading").json()["running"]:
            return client.get(where).text
        time.sleep(0.02)
    raise AssertionError("the reading never ended")


def test_a_reading_in_which_nothing_could_be_read_is_not_kept_and_says_why(store, library, tmp_path):
    client = client_with(store, library, tmp_path, UnsteadyModel("section"))  # every prompt names its section
    where = upload(client, "ecm.pdf", guide_pdf())
    page = settled(client, where)
    assert "Nothing could be read: the API returned 400: usage limit reached. Nothing was kept." in page
    assert "Not read yet" in page and "Every passage is accounted for" not in page
    assert "not read yet" in client.get("/guides").text


def test_passages_that_failed_are_shown_with_the_reason_and_read_again_alone(store, library, tmp_path):
    model = UnsteadyModel("HISTORY")
    client = client_with(store, library, tmp_path, model)
    where = upload(client, "ecm.pdf", guide_pdf())
    page = settled(client, where)
    assert "1 passage could not be read: the API returned 400: usage limit reached. What was read is kept." in page
    assert "2 hold none and say why" in page and "1 could not be read" in page and "Read it again" in page

    model.down, before = set(), model.asked
    page = settled(client, where)
    assert model.asked == before + 1  # only the passage that failed was read again
    assert "3 hold none and say why" in page and "0 could not be read" in page and "Read it again" not in page
    assert client.get(f"{where}/reading").json() == {"running": False, "done": 0, "total": 0}


def test_the_guides_list_offers_a_filter_only_once_it_is_long_enough_to_need_one(client, store):
    upload(client, "ecm.pdf", guide_pdf())
    few = client.get("/guides").text
    assert "data-pinned" in few and "Filter by title" not in few
    assert 'data-sorts="a.guide-row"' in few and 'data-sort="date">Edition' in few  # columns sort
    for number in range(1, 10):
        letter = Document(f"apl-{number}", f"apl-{number}.pdf", (f"ALL PLAN LETTER 25-{number:03d}\nSUBJECT: TOPIC {number}\nPURPOSE", "The MCP must act."))
        Shelf(store).add(letter)
    many = client.get("/guides").text
    assert "Filter by title" in many and "10 of 10 shown" in " ".join(many.split()).replace("<span id=\"shown\">10</span>", "10")
    assert 'data-text="apl 25-003: topic 3' in many


def test_obligations_are_one_list_across_guides_with_a_line_for_where_the_plan_stands(client, store):
    empty = client.get("/obligations").text
    assert "Nothing here yet" in empty and "none yet: read a Guide or a letter" in client.get("/").text

    where = upload(client, "ecm.pdf", guide_pdf())
    read(client, where)
    page = " ".join(client.get("/obligations").text.split())
    assert "<b>10</b> obligations on the plan, from 1 guide. <b>0</b> checked against your policies" in page
    assert 'class="unchecked" style="flex-grow: 10"' in page and "Not checked <b>10</b>" in page  # the whole line is unchecked
    assert "The MCP shall keep a record of every referral." in page and "DHCS must publish the rates" not in page
    assert f'href="{where}?filter=everyone#p2"' in page  # an unchecked obligation opens where it was read

    document_id = where.rsplit("/", 1)[1]
    first = store.extraction(document_id, Extraction).requirements[0]
    client.post(f"/reviews/{document_id}/rows/{first.id}/decision", data={"verdict": "not_found"})
    page = " ".join(client.get("/obligations").text.split())
    assert "<b>1</b> checked against your policies, <b>1</b> decided by you" in page
    assert 'class="not_found" style="flex-grow: 1"' in page and 'class="unchecked" style="flex-grow: 9"' in page
    only = " ".join(client.get("/obligations?state=not_found").text.split())
    assert '<span id="shown">1</span> of 1 shown' in only and "keep a record of every referral" not in only
    home = " ".join(client.get("/").text.split())
    assert 'data-href="/obligations"' in home and "10 from every Guide and letter" in home and "1 to write or update" in home
