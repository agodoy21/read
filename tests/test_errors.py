"""Failures: what is logged, what is shown, and that one of them never stops the rest."""

import logging
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from readily import logs, wiring
from readily.cli import main
from readily.core.decide import Cutoffs
from readily.core.model import ModelError
from readily.demo import FORM_ID, seed
from readily.errors import ReadilyError, report, said
from readily.infra.claude import ClaudeModel
from readily.web.app import create_app
from readily.web.runs import Runs

log = logging.getLogger("test")


@pytest.fixture
def client(store, library, tmp_path) -> TestClient:
    seed(store, library)
    return TestClient(create_app(store, data=tmp_path), follow_redirects=False)


def test_an_expected_failure_is_one_line_and_an_unexpected_one_is_logged_with_where_it_came_from(caplog):
    assert report(log, "could not assess Q1", ModelError("rate limited")) == "rate limited"
    expected = caplog.records[-1]
    assert expected.levelname == "WARNING" and expected.exc_info is None and expected.getMessage() == "could not assess Q1: rate limited"

    assert report(log, "could not assess Q2", KeyError("claims")) == "'claims'"
    unexpected = caplog.records[-1]
    assert unexpected.levelname == "ERROR" and unexpected.exc_info[0] is KeyError
    assert said(RuntimeError()) == "RuntimeError"  # an error that says nothing is named by its kind


def test_logging_is_set_up_in_one_place_and_a_level_nobody_knows_means_the_usual_one(monkeypatch):
    monkeypatch.setenv("READILY_LOG", "loud")
    logs.setup()  # does not raise
    assert all(logging.getLogger(name).level == logging.WARNING for name in logs.CHATTY)


def test_a_page_that_is_not_there_says_so_as_a_page(client):
    missing = client.get("/policies/nothing-here")
    assert missing.status_code == 404 and "<h1>Not found</h1>" in missing.text and "No such policy." in missing.text
    assert 'href="/">Back to Readiness</a>' in missing.text
    assert client.get("/no/such/address").status_code == 404


def test_a_fault_in_a_page_is_logged_once_under_a_reference_and_she_sees_only_the_reference(client, store, monkeypatch, caplog):
    monkeypatch.setattr(store, "guides", lambda: 1 / 0)
    broken = client.get("/guides")
    assert broken.status_code == 500 and "Something went wrong" in broken.text and "ZeroDivisionError" not in broken.text
    (record,) = [r for r in caplog.records if r.name == "readily.web.errors"]
    reference = record.getMessage().rsplit(" ", 1)[1]
    assert record.getMessage().startswith("GET /guides failed, reference ") and record.exc_info[0] is ZeroDivisionError
    assert f"<b>{reference}</b>" in broken.text
    assert client.get("/healthz").json() == {"ok": True}  # and the app is still up


def test_a_run_that_fails_as_a_whole_ends_and_says_why_beside_the_run_button(store, caplog):
    def no_rows(document_id):
        raise KeyError("no such review")

    runs = Runs(store, lambda document_id: None, requirements=no_rows)
    runs._work(FORM_ID, None, None)  # what the background thread runs
    assert not runs.running(FORM_ID) and runs.blocked(FORM_ID).startswith("The run stopped: ") and "Press Run to go on" in runs.blocked(FORM_ID)
    assert any(r.levelname == "ERROR" and r.exc_info for r in caplog.records)


def test_a_file_that_is_not_a_pdf_among_new_policies_is_skipped_and_not_kept(client, tmp_path):
    added = client.post("/policies", files=[("files", ("notes.txt", b"not a pdf at all", "text/plain"))])
    assert added.status_code == 303 and "1%20skipped%20%28not%20a%20readable%20PDF%29" in added.headers["location"]
    assert not (tmp_path / "policies" / "notes.txt").exists()


def test_a_command_that_fails_as_expected_ends_in_one_plain_line(tmp_path, monkeypatch):
    monkeypatch.setattr("readily.cli.load_keys", lambda: None)
    with pytest.raises(SystemExit, match=r"^readily: .*No such file"):
        main(["--db", str(tmp_path / "t.sqlite"), "form", str(tmp_path / "missing.pdf")])

    def fails(args, store):
        raise ReadilyError("the model key has reached its usage limit")

    monkeypatch.setattr("readily.cli.library.search", fails)
    with pytest.raises(SystemExit, match=r"^readily: the model key has reached its usage limit$"):
        main(["--db", str(tmp_path / "t.sqlite"), "search", "hospice"])


def test_a_model_reply_that_does_not_fit_is_a_model_error_and_nothing_else(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "not-a-key")
    model = ClaudeModel("a-model", "low")
    reply = SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text="not json")], usage=SimpleNamespace(input_tokens=1, output_tokens=1))
    model._client = SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(create=lambda **asked: reply)))
    with pytest.raises(ModelError, match="did not fit"):
        model.ask("anything", Cutoffs)
    reply.content = []  # a reply with no text at all
    with pytest.raises(ModelError, match="did not fit"):
        model.ask("anything", Cutoffs)


def test_damaged_cut_offs_do_not_stop_a_review(tmp_path, monkeypatch, caplog):
    damaged = tmp_path / "cutoffs.json"
    damaged.write_text("{")
    monkeypatch.setattr(wiring, "CUTOFFS", damaged)
    assert wiring.cutoffs() == Cutoffs() and "the default cut-offs stand in" in caplog.text
