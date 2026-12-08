"""The web pages, driven through the invented demo review. No real model, no real files."""

import re
import threading
import time
from pathlib import Path
from urllib.parse import unquote

import pytest
from conftest import no_key, tiny_pdf
from fastapi.testclient import TestClient

from readily.core.sources import QuestionnaireParser
from readily.demo import FORM_ID, seed
from readily.domain import Document
from readily.infra.store import Store
from readily.web.app import create_app
from readily.web.documents import split_at
from readily.web.reviews import NO_POLICIES
from readily.web.runs import Runs


class FailingReview:
    """Stands in for the reviewer when the model is down."""

    def __init__(self, document_id: str):
        self.document_id = document_id

    def finding_for(self, requirement):
        raise RuntimeError("model down")


@pytest.fixture
def client(store, library, tmp_path) -> TestClient:
    seed(store, library)
    return TestClient(create_app(store, data=tmp_path, review=FailingReview), follow_redirects=False)


def words(html: str) -> str:
    """What a page says, without its markup."""
    return " ".join(re.sub(r"<[^>]+>", "", html).split())


def test_home_lists_the_library_and_the_review(client):
    page = client.get("/").text
    assert "2 loaded · 2 apply to Medi-Cal" in words(page)
    assert "<title>Readily · Every answer, proven on the page</title>" in page
    assert "<h1>Readiness</h1>" in page and '<a href="/">readiness</a>' in client.get("/policies").text  # the page is named for the whole job
    assert "Demo hospice form (APL 99-001)" in page and "5 rows · 0 decided" in words(page)
    assert 'data-href="/policies"' in page and 'data-href="/guides"' in page  # each card leads to its list
    assert 'id="open-feedback"' in page and '<dialog id="feedback"' in page and "Send feedback" in page
    assert 'id="open-feedback"' not in client.get("/policies").text  # the home page only
    assert '<dialog id="viewer"' in page and 'target="page"' in client.get(f"/reviews/{FORM_ID}?filter=all&row=demo-q2").text  # a cited page opens over this one
    said = words(page)  # the picture of how the work fits together, with the real counts
    assert said.index("Review a DHCS Guide") < said.index("Review a questionnaire") < said.index("On file") < said.rindex("Guides and letters")
    assert "Drop a Guide or a letter" in said and "Drop a Submission Review Form" in said  # two things to do, each with its own way in
    assert "DHCS requires 0 Guides and letters" in said and "Your policies prove it 2 policies" in said
    assert "DHCS asks 5 questions 0 decided · 1 questionnaire" in said and "checked against" in said and "answered from" in said
    assert 'data-tip="Only policies marked Medi-Cal are searched for evidence.' in page


def test_review_page_says_what_was_found_and_never_met(client):
    page = client.get(f"/reviews/{FORM_ID}?row=demo-q2").text
    assert "Partly found" in page and "Evidence found" in page
    assert ">Met<" not in page
    assert "within twenty-four (24) hours" in page and "EX.100, page 1" in page
    assert "EX.100 cites APL 90-014 and not APL 99-001" in page  # the policy predates the letter
    assert "Not run yet" in page  # Q5 has no finding, and that is not shown as "not found"


def test_a_decision_is_appended_and_moves_to_the_next_undecided_row(client):
    url = f"/reviews/{FORM_ID}/rows/demo-q1/decision"
    first = client.post(url, data={"verdict": "met", "note": "checked page 1"})
    assert first.status_code == 303 and first.headers["location"].endswith("row=demo-q2")
    client.post(url, data={"verdict": "partial", "note": "second thoughts"})

    page = client.get(f"/reviews/{FORM_ID}?filter=all&row=demo-q1").text
    assert "checked page 1" in page and "second thoughts" in page  # both kept as history
    assert "5 rows · 1 decided" in words(client.get("/").text)


def test_the_page_view_marks_the_quote(client):
    quote = "or no later than seven (7) calendar days after the election"
    page = client.get("/documents/demo-EX.100/pages/2", params={"quote": quote}).text
    assert f'<mark id="quote">{quote}</mark>' in page
    assert client.get("/documents/demo-EX.100/pages/9").status_code == 404
    assert split_at("abc", "zzz") == ("abc", "", "")


def test_gap_list_leaves_out_accepted_rows_and_never_answers_for_undecided_ones(client):
    client.post(f"/reviews/{FORM_ID}/rows/demo-q1/decision", data={"verdict": "met"})
    client.post(f"/reviews/{FORM_ID}/rows/demo-q4/decision", data={"verdict": "conflict", "note": "fix the deadline"})
    lines = client.get(f"/reviews/{FORM_ID}/export.csv").text.splitlines()
    assert not any(line.startswith("Q1,") for line in lines)
    assert any(line.startswith("Q4,") and ",yes,Conflict," in line and "fix the deadline" in line for line in lines)
    assert any(line.startswith("Q3,") and ",no,Not found," in line for line in lines)


def test_a_failed_row_is_shown_as_could_not_assess(client):
    client.post(f"/reviews/{FORM_ID}/run")
    for _ in range(50):
        if "working…" not in client.get(f"/reviews/{FORM_ID}").text:
            break
        time.sleep(0.05)
    page = client.get(f"/reviews/{FORM_ID}?row=demo-q5").text
    assert "Could not assess this row: model down" in page
    assert "4 of 5 read" in page  # the four finished rows are untouched


def test_without_a_model_key_the_page_says_so(store, library, tmp_path):
    seed(store, library)
    client = TestClient(create_app(store, data=tmp_path, review=no_key), follow_redirects=False)
    client.post(f"/reviews/{FORM_ID}/run")
    assert "No model key is set" in client.get(f"/reviews/{FORM_ID}").text


def test_the_library_lists_current_policies_and_filters_by_program(client):
    page = client.get("/policies").text
    assert "EX.100" in page and "Hospice Coverage" in page and "EX.200" in page
    assert "Medi-Cal <b>2</b>" in page and "Other programs <b>0</b>" in page
    assert "EX.100" not in client.get("/policies?program=other").text
    assert 'href="?program=other" data-swap' in page and 'data-region="rows" data-list' in page  # a filter changes the list in place
    assert 'data-sorts="a.policy-row"' in page and 'data-sort="date">Revised' in page and 'data-value="2024-09-01"' in page  # columns sort
    assert 'aria-label="Back to top"' in page and 'aria-label="Go to the bottom"' in page  # shown by the page itself, once it is long


def test_a_policy_shows_its_pages_and_what_is_searched(client):
    page = client.get("/policies/demo-EX.100?view=pages").text
    assert "Revised 01 Sep 2024 · 2 pages · applies to Medi-Cal" in page
    assert 'href="#page-1"' in page and 'href="#page-2"' in page  # the searched sections, by page
    assert 'id="page-2"' in page and "seven (7) calendar days" in page
    assert client.get("/policies/demo-form").status_code == 404  # a form is not a policy


def test_the_pin_step_suggests_the_policy_most_questions_point_at(client):
    page = client.get(f"/reviews/{FORM_ID}/pins").text
    assert "Which policy do you expect the answers in?" in page
    assert 'value="EX.100"' in page and "of 5" in page


def test_a_pinned_policy_is_saved_and_shown_and_an_unknown_one_is_refused(client, store):
    refused = client.post(f"/reviews/{FORM_ID}/pins", data={"numbers": "EX.100", "more": "ZZ.999"})
    assert refused.headers["location"].startswith(f"/reviews/{FORM_ID}/pins?note=")
    assert store.pins(FORM_ID) == []  # nothing changed

    client.post(f"/reviews/{FORM_ID}/pins", data={"numbers": "EX.100", "more": "EX.200, EX.200"})
    assert store.pins(FORM_ID) == ["EX.100", "EX.200"]
    assert "Read in full: EX.100, EX.200" in client.get(f"/reviews/{FORM_ID}").text


FORM = tuple(f"{n}. Does the P&P state that requirement number {n} is met in full by the plan?\n(Reference: APL 25-008, page {n})\n Yes   No\nCitation:\n" for n in range(1, 7))


def upload(client: TestClient, name: str, body: bytes) -> str:
    """Where the upload sends her, in plain words."""
    return unquote(client.post("/reviews", files={"file": (name, body, "application/pdf")}).headers["location"])


def test_a_file_that_is_not_a_form_is_refused_with_a_reason_and_nothing_is_kept(client, store, tmp_path):
    before = len(store.reviews())
    assert upload(client, "notes.txt", b"hello") == "/?refused=notes.txt: This is not a PDF."
    assert upload(client, "prose.pdf", tiny_pdf("Nothing is asked here. " * 20)).startswith("/?refused=prose.pdf: No questions found.")
    policy = "Policy: GG.1503\nTitle: Hospice\nDepartment: Medical\n" + "The plan shall provide hospice. " * 10
    assert upload(client, "GG.1503.pdf", tiny_pdf(policy)) == "/?refused=GG.1503.pdf: This is policy GG.1503. Add it under Policies instead."
    assert len(store.reviews()) == before and not (tmp_path / "forms").exists()
    assert "This is not a PDF." in client.get("/?refused=notes.txt: This is not a PDF.").text


def test_a_form_becomes_a_review_and_she_sees_what_was_read_before_it_runs(client, store, tmp_path):
    before = len(store.reviews())
    where = upload(client, "form.pdf", tiny_pdf(*FORM))
    assert where.startswith("/reviews/") and where.endswith("/pins")
    assert (tmp_path / "forms" / "form.pdf").exists() and len(store.reviews()) == before + 1
    page = client.get(where).text
    assert "6 questions read from 6 pages" in page and "requirement number 1 is met" in page and "and 3 more" in page
    assert "about 1 minute" in page
    assert upload(client, "form.pdf", tiny_pdf(*FORM)) == where and len(store.reviews()) == before + 1  # the same file opens the same review


def test_a_form_is_not_taken_before_any_policy_is_loaded(tmp_path):
    empty = TestClient(create_app(Store(), data=tmp_path), follow_redirects=False)
    assert upload(empty, "form.pdf", tiny_pdf(*FORM)) == f"/?refused={NO_POLICIES}"


class SlowReview:
    """Counts how many questions are being assessed at once. The second one fails."""

    def __init__(self):
        self.now = self.most = 0
        self._lock = threading.Lock()

    def finding_for(self, requirement):
        with self._lock:
            self.now += 1
            self.most = max(self.most, self.now)
        time.sleep(0.05)
        with self._lock:
            self.now -= 1
        if requirement.label == "Q2":
            raise RuntimeError("model down")


def test_a_run_assesses_several_questions_at_once_and_one_failure_stops_none(store):
    form = Document("form", "form.pdf", FORM)
    extraction = QuestionnaireParser().requirements(form)
    store.save_extraction(form.id, extraction)
    review = SlowReview()
    runs = Runs(store, lambda document_id: review, workers=4)
    runs.start(form.id)
    for _ in range(100):
        if not runs.running(form.id):
            break
        time.sleep(0.02)
    assert review.most > 1 and not runs.running(form.id)
    failed = {r.label for r in extraction.requirements if runs.error(r.id)}
    assert failed == {"Q2"} and runs.error(extraction.requirements[1].id) == "model down"


def test_a_policy_is_shown_one_sentence_at_a_time_with_what_rests_on_each(client):
    page = words(client.get("/policies/demo-EX.100").text)
    assert "5 commitments, one sentence each, exactly as written: 3 must, 0 may, 2 state how things are." in page
    assert "4 carry a number or a deadline. 3 are relied on as evidence." in page  # one of the four is a letter's number
    assert "Example Health Plan shall respond to a hospice referral from a Hospice Provider within twenty-four (24) hours of receipt." in page
    assert "Relied on by: Demo hospice form (APL 99-001), Q2" in page and "Open page 1" in page

    raw = client.get("/policies/demo-EX.100").text
    assert raw.index("data-pinned") < raw.index('class="search"') < raw.index('class="chips"') < raw.index("data-list")  # search and filters pin above the list

    relied = words(client.get("/policies/demo-EX.100?kind=relied").text)
    assert "3 commitments shown" in relied and "shall not require prior authorization" not in relied
    found = words(client.get("/policies/demo-EX.100?kind=all&q=seven+calendar").text)
    assert "1 commitment shown" in found and "no later than seven (7) calendar days" in found
    procedure = words(client.get("/policies/demo-EX.100?kind=all&section=PROCEDURE").text)
    assert "2 commitments shown" in procedure and "twenty-four (24) hours" not in procedure.split("commitments shown")[1]


def test_a_quote_on_a_review_row_leads_to_its_sentence_in_the_policy(client, store):
    row = client.get(f"/reviews/{FORM_ID}?filter=all&row=demo-q2").text
    sentence = next(c for c in store.commitments_of("demo-EX.100") if "twenty-four (24) hours" in c.text)
    assert f'href="/policies/demo-EX.100#c{sentence.id}"' in row and "In the policy" in row
    assert f'id="c{sentence.id}"' in client.get("/policies/demo-EX.100").text


def test_commitments_are_searched_across_the_library_and_the_list_counts_them(client):
    asking = words(client.get("/commitments").text)
    assert "7 sentences in 2 policies" in asking and "Type a few words and get sentences back" in asking
    found = words(client.get("/commitments?q=written+notice+business+days").text)
    assert "EX.200" in found and "shall send written notice to the Member within three (3) business days" in found
    assert "Must" in found and "Number or deadline" in found
    relied = client.get("/commitments?q=hospice+referral+hours").text
    assert "Relied on" in relied and 'href="/policies/demo-EX.100#c' in relied
    assert "No sentence in your policies says that" in client.get("/commitments?q=xylophone").text

    listed = client.get("/policies").text
    assert 'data-sort="number"><span data-tip="A policy&#39;s sentences' in listed and "Search commitments" in listed
    assert words(client.get("/").text).count("7 commitments") == 2  # on the home picture, and beside the policies


def test_a_revised_policy_says_which_sentences_went_and_which_answers_rested_on_them(client, store, library):
    from datetime import date

    from readily.demo import _HOSPICE
    from readily.domain import Document, PolicyHeader

    revised = tuple(page.replace("within twenty-four (24) hours of receipt", "within two (2) business days of receipt") for page in _HOSPICE)
    header = PolicyHeader("EX.100", "Hospice Coverage", frozenset({"Medi-Cal"}), date(2025, 6, 1))
    library.add(Document("demo-EX.100-2025", "EX.100.pdf", revised, header))

    note = words(client.get("/policies/demo-EX.100-2025").text)
    assert "This revision removed 1 commitment and added 1 since the one of 01 Sep 2024." in note
    assert "1 answer rested on a sentence that went: Demo hospice form (APL 99-001), Q2. It needs another look." in note
    assert "This is an older revision" in client.get("/policies/demo-EX.100").text


def test_a_review_has_two_parts_and_a_row_is_in_exactly_one_of_them(client):
    decide = words(client.get(f"/reviews/{FORM_ID}").text)
    assert "1Decide5 left" in decide and "2Summary0 decided" in decide and "0 of 5 decided" in decide
    assert "The tool found All 5 Evidence found 1 Partly found 1 Not found 1 Conflict 1 Not run yet 1" in decide  # what the tool found, never a decision
    assert "Nothing decided yet." in client.get(f"/reviews/{FORM_ID}?view=summary").text

    client.post(f"/reviews/{FORM_ID}/rows/demo-q3/decision", data={"verdict": "partial"})
    decide = client.get(f"/reviews/{FORM_ID}?view=decide")
    assert "1Decide4 left" in words(decide.text) and "row=demo-q3" not in decide.text  # a decided row has left the queue
    summary = client.get(f"/reviews/{FORM_ID}?view=summary")
    said = words(summary.text)
    assert "You decided 1 of 5. 4 still to decide." in said
    assert "Your decisions All 1 Evidence found 0 Partly found 1 Not found 0 Conflict 0 Differs from the tool 1 No sentence on file 1" in said  # by her decision, not the tool's
    assert "row=demo-q3" in summary.text and "row=demo-q1" not in summary.text and 'id="accept"' not in summary.text
    opened = client.get(f"/reviews/{FORM_ID}?row=demo-q3")  # a decision is opened from the summary to change it
    assert "You decided Partly found. The tool found not found." in words(opened.text) and "Change it to" in opened.text and "Back to the summary" in opened.text


def test_a_link_to_a_row_opens_the_part_that_row_is_in(client):
    client.post(f"/reviews/{FORM_ID}/rows/demo-q1/decision", data={"verdict": "met"})
    decided = client.get(f"/reviews/{FORM_ID}?filter=all&row=demo-q1").text
    assert 'class="stage on" href="?view=summary"' in decided and "You decided" in decided
    waiting = client.get(f"/reviews/{FORM_ID}?filter=all&row=demo-q2").text
    assert 'class="stage on" href="?view=decide"' in waiting and 'id="accept"' in waiting


def test_deciding_stays_in_one_kind_while_it_lasts_and_ends_in_the_summary(client):
    rows = [f"demo-q{n}" for n in range(1, 6)]
    kept = client.post(f"/reviews/{FORM_ID}/rows/demo-q4/decision", data={"verdict": "conflict", "filter": "conflict"})
    assert kept.headers["location"].endswith("?filter=all&row=demo-q5")  # no other conflict is left, so on to the next row of any kind
    changed = client.post(f"/reviews/{FORM_ID}/rows/demo-q4/decision", data={"verdict": "partial", "view": "summary"})
    assert changed.headers["location"].endswith("?row=demo-q4")  # a decision changed in the summary stays in view
    for row in rows[:3] + rows[4:]:
        last = client.post(f"/reviews/{FORM_ID}/rows/{row}/decision", data={"verdict": "not_found"})
    assert last.headers["location"].endswith("?view=summary")  # nothing is left to decide
    assert 'class="stage on" href="?view=summary"' in client.get(f"/reviews/{FORM_ID}").text  # and that is where the review now opens
    assert "Every row is decided." in client.get(f"/reviews/{FORM_ID}?view=decide").text


def test_a_page_is_never_shown_from_a_kept_copy_and_the_home_counts_follow_what_is_written(client, store):
    assert client.get("/").headers["cache-control"] == "no-store" and client.get("/policies").headers["cache-control"] == "no-store"
    assert "cache-control" not in client.get("/static/style.css").headers  # the stylesheet is named by its date, so it may be kept
    home = client.get("/").text
    assert all(f'data-live="{part}"' in home for part in ("flow", "guides under way", "questionnaires under way", "guides on file", "obligations on file", "policies on file"))
    script = client.get("/static/page.js").text
    assert 'src="/static/page.js?v=' in home and "fetch('/changes')" in script and "if (event.persisted) location.reload()" in script

    before = client.get("/changes").json()
    assert client.get("/changes").json() == before  # reading moves nothing
    client.post(f"/reviews/{FORM_ID}/rows/demo-q1/decision", data={"verdict": "met"})
    assert client.get("/changes").json() != before  # a decision is a change


def test_the_tray_keeps_its_styles_to_itself():
    """Its rows once shared a class name with the home page's two cards, and bent them out of shape."""
    styles = (Path(__file__).parent.parent / "readily/web/static/style.css").read_text()
    tray = styles[styles.index("/* Work under way: one small tray") :]
    selectors = [line.split("{")[0] for line in tray.splitlines() if "{" in line and not line.lstrip().startswith(("@", "/*", "font-size", "from", "50%"))]
    assert selectors and all(part.strip().startswith(".activity") for selector in selectors for part in selector.split(","))


def test_the_whole_questionnaire_opens_over_the_review_with_the_open_question_marked(client, store):
    review = client.get(f"/reviews/{FORM_ID}?row=demo-q2").text
    link = re.search(r'<a class="button" target="page" href="([^"]+)">', review).group(1).replace("&amp;", "&")
    assert link.startswith(f"/documents/{FORM_ID}/pages?page=") and "View the questionnaire" in review  # target="page" opens it in the viewer

    form = store.document(FORM_ID)
    whole = client.get(f"/documents/{FORM_ID}/pages").text
    assert whole.count('<pre class="page">') == len(form.pages) and "<mark" not in whole and f"Page 1 of {len(form.pages)}" in whole
    assert client.get("/documents/nothing/pages").status_code == 404

    spread = Document("spread", "spread.pdf", ("First page.", "Does the P&P state that\nhospice is covered?  Yes or no."))
    store.save_document(spread)
    marked = client.get("/documents/spread/pages?page=2&quote=Does the P%26P state that hospice is covered?").text
    assert '<mark id="quote">Does the P&amp;P state that\nhospice is covered?</mark>' in marked  # found across the line break, marked as the page has it
    assert "The sentence is marked on page 2" in marked and marked.count("<mark") == 1


SENTENCE = "shall respond to a hospice referral from a Hospice Provider within twenty-four (24) hours"


def test_a_decision_that_differs_from_the_tool_can_carry_her_own_evidence_proved_on_the_page(client, store):
    review = client.get(f"/reviews/{FORM_ID}?row=demo-q3").text
    assert '<dialog id="evidence"' in review and 'src="/static/review.js?v=' in review and "All of this is optional." in review
    assert "fetch('/policy-names')" in client.get("/static/review.js").text
    assert "<datalist" not in review and 'role="combobox"' in review  # the browser's own list narrows to the chosen policy and cannot be reopened

    url = f"/reviews/{FORM_ID}/rows/demo-q3/decision"
    client.post(
        url,
        data={"verdict": "met", "policy": "EX.100 · Hospice Coverage", "quote": "shall respond to a hospice  referral from a\nHospice Provider within twenty-four (24) hours", "note": "it is in B"},
    )
    (decision,) = store.decisions("demo-q3")
    assert decision.cited == "" and decision.evidence.page == 1 and decision.evidence.quote.startswith("shall respond to a hospice referral")  # found on the page, in the page's own wording
    page = client.get(f"/reviews/{FORM_ID}?row=demo-q3").text
    assert "Your evidence" in page and "EX.100, page 1" in page and f"/documents/{decision.evidence.document_id}/pages/1?quote=" in page

    client.post(url, data={"verdict": "conflict", "quote": SENTENCE})  # no policy named: the sentence is searched for
    assert store.decisions("demo-q3")[-1].evidence.document_id == decision.evidence.document_id
    assert "The sentence you say conflicts" in client.get(f"/reviews/{FORM_ID}?row=demo-q3").text


def test_evidence_she_offers_that_is_on_no_page_is_kept_as_her_words_and_said_to_be_unproven(client, store):
    url = f"/reviews/{FORM_ID}/rows/demo-q3/decision"
    client.post(url, data={"verdict": "partial", "policy": "EX.100", "quote": "The plan answers every referral within one hour."})
    decision = store.decisions("demo-q3")[-1]
    assert decision.evidence is None and decision.cited == "EX.100 “The plan answers every referral within one hour.”"
    assert "It was not found word for word on a page" in client.get(f"/reviews/{FORM_ID}?row=demo-q3").text

    client.post(url, data={"verdict": "met"})  # nothing offered: a decision as before
    plain = store.decisions("demo-q3")[-1]
    assert plain.evidence is None and plain.cited == "" and len(store.decisions("demo-q3")) == 2


def test_the_dialog_can_name_a_policy_and_find_a_sentence(client):
    assert client.get("/policy-names").json() == {"names": ["EX.100 · Hospice Coverage", "EX.200 · Member Notices"]}
    found = client.get("/commitments/find?q=hospice referral twenty-four hours").json()["found"]
    assert found[0]["number"] == "EX.100" and found[0]["page"] == 1 and "twenty-four (24)" in found[0]["text"]
    assert client.get("/commitments/find?q=").json() == {"found": [], "total": 0} and client.get("/commitments/find?q=zebra crossing").json()["found"] == []


def test_no_page_carries_a_script_of_its_own(client):
    """Every script is a module file, so each has its own names and a browser can keep it."""
    for address in ("/", "/policies", "/guides", "/obligations", "/reviews", f"/reviews/{FORM_ID}", "/commitments"):
        page = client.get(address).text
        assert "<script>" not in page and 'type="module" src="/static/page.js?v=' in page and 'src="/static/tray.js?v=' in page


def test_policies_added_from_the_page_are_capped_in_size_and_a_file_too_large_is_named(client, tmp_path, monkeypatch):
    monkeypatch.setattr("readily.web.policies.LARGEST_UPLOAD", 1000)
    added = client.post("/policies", files=[("files", ("huge.pdf", b"%PDF-" + b"0" * 2000, "application/pdf"))])
    assert "skipped%20%28larger%20than" in added.headers["location"] and not (tmp_path / "policies" / "huge.pdf").exists()


def test_a_commitment_opens_its_page_with_its_sentence_marked_though_the_page_breaks_the_line(client, store):
    """A commitment is kept with its line breaks taken out; the page it came from still has them."""
    store.save_document(Document("wrapped", "wrapped.pdf", ("A PCP shall provide oral or written\nanticipatory guidance to the parent(s)\nof a child Member. More follows.",)))
    sentence = "A PCP shall provide oral or written anticipatory guidance to the parent(s) of a child Member."
    page = client.get(f"/documents/wrapped/pages/1?quote={sentence}").text
    assert '<mark id="quote">A PCP shall provide oral or written\nanticipatory guidance to the parent(s)\nof a child Member.</mark>' in page
    assert "with the quote marked" in page and "No quote is marked" not in page
    assert split_at("one two three", "two") == ("one ", "two", " three") and split_at("one two", "absent words here") == ("one two", "", "")

    policy = client.get("/policies").text
    document_id = re.search(r'href="/policies/([^"?#]+)"', policy).group(1)
    for link in re.findall(r'href="(/documents/[^"]+/pages/\d+\?quote=[^"]+)" target="page"', client.get(f"/policies/{document_id}").text):
        assert "<mark" in client.get(link.replace("&amp;", "&")).text  # every commitment of a real policy page opens marked


def test_a_row_can_be_searched_for_by_hand_with_the_first_searches_made_out_and_decided_from_there(client, store):
    review = client.get(f"/reviews/{FORM_ID}?row=demo-q3").text
    assert 'id="find"' in review and '<dialog id="finder"' in review and 'src="/static/finder.js?v=' in review
    assert review.count("data-lead ") >= 2 and "The whole question" in review  # the searches worth trying first are on the page
    decide = review[review.index('class="finder-decide"') :]
    assert f'action="/reviews/{FORM_ID}/rows/demo-q3/decision"' in review and all(f'value="{verdict}"' in decide for verdict in ("met", "partial", "conflict"))

    client.post(f"/reviews/{FORM_ID}/rows/demo-q3/decision", data={"verdict": "met", "policy": "EX.100 · Hospice Coverage", "quote": SENTENCE})
    assert store.decisions("demo-q3")[-1].evidence.page == 1  # what the finder sends is a decision like any other, proved on the page


def test_the_sentence_search_narrows_by_kind_by_program_and_by_policy(client):
    def find(**asked):
        return client.get("/commitments/find", params={"q": "hospice referral notice member", **asked}).json()

    everything = find(limit=50)
    assert everything["total"] == len(everything["found"]) > 1
    assert {"document_id", "number", "title", "page", "section", "text", "binds", "measured"} <= set(everything["found"][0])
    assert {hit["binds"] for hit in find(kind="must", limit=50)["found"]} == {"must"}
    assert all(hit["measured"] for hit in find(kind="measured", limit=50)["found"])
    assert {hit["number"] for hit in find(policy="EX.200 · Member Notices", limit=50)["found"]} == {"EX.200"}
    assert find(policy="ZZ.999") == {"found": [], "total": 0}  # a policy that is not in the library
    assert len(find(limit=1)["found"]) == 1 and find(limit=1)["total"] == everything["total"]  # the count is of everything found


def test_the_summary_says_what_the_deciding_has_come_to_and_each_decision_can_be_reopened(client):
    for row, verdict in (("demo-q1", "met"), ("demo-q2", "partial"), ("demo-q3", "met"), ("demo-q4", "not_found")):
        client.post(f"/reviews/{FORM_ID}/rows/{row}/decision", data={"verdict": verdict})
    page = client.get(f"/reviews/{FORM_ID}?view=summary").text
    said = words(page)
    for heading in ("What you decided", "Worth a second look", "For the policy owners", "Where the evidence came from", "Still to decide", "Your decisions"):
        assert heading in said
    assert "Decided differently from the tool2" in said and "With no sentence on file1" in said  # Q3 claims more than was proved; Q4 was lowered, which needs no sentence
    assert "To updateEX.1001" in said and "Open the gap list" in said and "Continue deciding" in said
    assert page.count('class="table-row decision-row"') == 4 and 'class="split review' not in page  # a summary, not the rows over again
    assert 'data-sorts="a.decision-row"' in page and 'data-filters="a.decision-row"' in page

    word = client.get(f"/reviews/{FORM_ID}?view=summary&filter=word").text
    assert word.count('class="table-row decision-row"') == 1 and "row=demo-q3" in word and "No sentence on file" in word
    assert client.get(f"/reviews/{FORM_ID}?view=summary&filter=changed").text.count('class="table-row decision-row"') == 2

    client.post(f"/reviews/{FORM_ID}/rows/demo-q3/decision", data={"verdict": "met", "view": "summary", "policy": "EX.100", "quote": SENTENCE})
    completed = words(client.get(f"/reviews/{FORM_ID}?view=summary").text)
    assert "With no sentence on file0" in completed and "Your sentence · EX.100, page 1" in completed  # put on file, it no longer stands out
