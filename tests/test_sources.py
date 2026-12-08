from pathlib import Path

import pytest
from conftest import FakeModel

from readily.core.ingest import PdfLoader, Sectioner
from readily.core.sources import (
    NOT_READ,
    TABLE,
    UNVERIFIED,
    DraftObligation,
    DraftSection,
    GuideExtractor,
    QuestionnaireParser,
)
from readily.core.verify import QuoteVerifier
from readily.domain import Document
from readily.infra.codec import parse_reply

GUIDE = Document(
    "guide",
    "guide.pdf",
    (
        "IV. OVERSIGHT\n(Updated January 2026)\n\nMCPs must audit each ECM Provider annually. "
        "MCPs must also report results to DHCS within 30 days. This section describes the programme.",
        "V. BACKGROUND\n\nThe programme began in 2022 and has grown since.",
    ),
)

FORM = Document(
    "form",
    "form.pdf",
    (
        "SUBMISSION REVIEW FORM\nReview Findings:\n1. Does the P&P state that hospice is provided upon\n"
        "election?\n(Reference: APL 25-008, page 1)\n Yes   No\nCitation:\n",
        "Rev. 08/2023\n2\n. Does the P&P state that Members remain enrolled?\n(Reference: APL 25 -008, pages 1-2)\n"
        " Yes   No\nCitation:\n3. Does the P&P regard ing audits allow inspection?\n(Reference: APL 25-008, page 16)",
    ),
)


def extractor(*replies) -> GuideExtractor:
    return GuideExtractor(FakeModel(*replies), Sectioner(), QuoteVerifier({"guide": GUIDE}.get))


AUDIT = DraftObligation("Audit each ECM Provider every year", "plan", "MCPs must audit each ECM Provider annually")
REPORT = DraftObligation("Report results within 30 days", "plan", "must also report results to DHCS within 30 days")
NONE = DraftSection(none_because="background only")


def test_extracts_obligations_with_proven_source_quotes():
    extraction = extractor(DraftSection((AUDIT, REPORT)), NONE).requirements(GUIDE)
    first, second = extraction.sections
    assert [r.text for r in first.requirements] == [AUDIT.text, REPORT.text]
    assert first.updated and not second.updated
    assert (second.requirements, second.none_because) == ((), "background only")
    assert extraction.unclaimed == ()


def test_reports_an_obliging_sentence_the_model_skipped():
    extraction = extractor(DraftSection((AUDIT,)), NONE).requirements(GUIDE)
    assert [c.quote for c in extraction.unclaimed] == ["MCPs must also report results to DHCS within 30 days."]
    assert extraction.unclaimed[0].page == 1


def test_drops_an_obligation_whose_quote_is_not_on_the_page():
    invented = DraftObligation("Audit monthly", "plan", "MCPs must audit each ECM Provider every month")
    extraction = extractor(DraftSection((invented,)), NONE).requirements(GUIDE)
    assert extraction.sections[0].requirements == ()
    assert extraction.sections[0].none_because == UNVERIFIED
    assert len(extraction.unclaimed) == 2


def test_a_passage_the_model_fails_on_is_reported_and_the_rest_are_still_read():
    extraction = extractor(DraftSection(), NONE).requirements(GUIDE)
    failed, background = extraction.sections
    assert failed.requirements == () and failed.none_because.startswith(NOT_READ)
    assert "no obligations and no reason" in failed.none_because
    assert background.none_because == "background only"
    assert len(extraction.unclaimed) == 2, "its obliging sentences still show as unclaimed"


def test_a_table_page_is_flagged_and_never_sent_to_the_model():
    table = Document("guide", "guide.pdf", ("I. POPULATIONS\n\n" + "X X | X " * 40,))
    model = FakeModel()
    extraction = GuideExtractor(model, Sectioner(), QuoteVerifier({"guide": table}.get)).requirements(table)
    assert extraction.sections[0].none_because == TABLE
    assert model.prompts == []


def test_the_same_obligation_keeps_its_id_between_runs():
    first = extractor(DraftSection((AUDIT,)), NONE).requirements(GUIDE).requirements[0]
    again = extractor(DraftSection((AUDIT,)), NONE).requirements(GUIDE).requirements[0]
    assert first.id == again.id


def test_parses_a_form_on_its_reference_lines():
    requirements = QuestionnaireParser().requirements(FORM).requirements
    assert [r.label for r in requirements] == ["Q1", "Q2", "Q3"]
    assert requirements[0].text == "Does the P&P state that hospice is provided upon election?"
    assert requirements[1].text == "Does the P&P state that Members remain enrolled?"
    assert requirements[1].reference == "APL 25 -008, pages 1-2"
    assert [r.source.page for r in requirements] == [1, 2, 2]
    assert all(r.actor == "plan" for r in requirements)


def test_parses_a_model_reply_wrapped_in_prose():
    reply = 'Here you go:\n{"obligations": [{"text": "t", "actor": "plan", "quote": "q"}], "none_because": null}'
    assert parse_reply(reply, DraftSection) == DraftSection((DraftObligation("t", "plan", "q"),), None)
    with pytest.raises(ValueError):
        parse_reply("no json here", DraftSection)


REAL_FORM = Path("data/forms/Regulatory Questionnaire.pdf")


@pytest.mark.skipif(not REAL_FORM.exists(), reason="sample files are not in data/")
def test_the_real_form_has_64_questions_numbered_in_order():
    requirements = QuestionnaireParser().requirements(PdfLoader().load(REAL_FORM)).requirements
    assert [r.label for r in requirements] == [f"Q{n}" for n in range(1, 65)]
    assert all(r.text.startswith(("Does", "Do", "Is", "Are")) for r in requirements)


def test_builds_a_strict_schema_for_a_model_answer():
    from readily.infra.codec import schema

    built = schema(DraftSection)
    assert built["required"] == ["obligations", "none_because"] and built["additionalProperties"] is False
    assert built["properties"]["none_because"] == {"anyOf": [{"type": "string"}, {"type": "null"}]}
    assert built["properties"]["obligations"]["items"]["required"] == ["text", "actor", "quote"]
