"""The web pages, driven through the invented demo review. No real model, no real files."""

import time

import pytest
from fastapi.testclient import TestClient

from readily.api import NO_KEY, create_app, split_at
from readily.demo import FORM_ID, seed


class FailingReview:
    """Stands in for the reviewer when the model is down."""

    def __init__(self, document_id: str):
        self.document_id = document_id

    def finding_for(self, requirement):
        raise RuntimeError("model down")


def _no_key(document_id: str):
    raise RuntimeError(NO_KEY)


@pytest.fixture
def client(store, library, tmp_path) -> TestClient:
    seed(store, library)
    return TestClient(create_app(store, data=tmp_path, review=FailingReview), follow_redirects=False)


def test_home_lists_the_library_and_the_review(client):
    page = client.get("/").text
    assert "2 loaded · 2 apply to Medi-Cal" in page
    assert "<title>Readily · Every answer, proven on the page</title>" in page
    assert "Demo hospice form (APL 99-001)" in page and "5 rows · 0 decided" in page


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
    assert "5 rows · 1 decided" in client.get("/").text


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
    client = TestClient(create_app(store, data=tmp_path, review=_no_key), follow_redirects=False)
    client.post(f"/reviews/{FORM_ID}/run")
    assert "No model key is set" in client.get(f"/reviews/{FORM_ID}").text


def test_the_library_lists_current_policies_and_filters_by_program(client):
    page = client.get("/policies").text
    assert "EX.100" in page and "Hospice Coverage" in page and "EX.200" in page
    assert "Medi-Cal <b>2</b>" in page and "Other programs <b>0</b>" in page
    assert "EX.100" not in client.get("/policies?program=other").text


def test_a_policy_shows_its_pages_and_what_is_searched(client):
    page = client.get("/policies/demo-EX.100").text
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
