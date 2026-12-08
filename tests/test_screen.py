"""The first look at an upload. Real PDF bytes go in; a document and its questions, or a reason, come out."""

from pathlib import Path

import pytest
from conftest import tiny_pdf

from readily.core.ingest import PdfLoader
from readily.core.screen import FormScreen, Refused
from readily.core.sources import QuestionnaireParser

FORM = (
    "SUBMISSION REVIEW FORM\nReview Findings:\n1. Does the P&P state that hospice is provided upon\nelection?\n"
    "(Reference: APL 25-008, page 1)\n Yes   No\nCitation:\n",
    "2. Does the P&P state that Members remain enrolled?\n(Reference: APL 25-008, pages 1-2)\n Yes   No\nCitation:\n"
    "3. Does the P&P regarding audits allow inspection of records?\n(Reference: APL 25-008, page 16)",
)
PROSE = "The programme began in 2022 and has grown since. " * 6
POLICY = "Policy: GG.1503\nTitle: Hospice Coverage\nDepartment: Medical Management\n\nI. PURPOSE\n" + PROSE
STATEMENTS = "\n".join(f"{n}. The plan keeps a record of every request. (Reference: APL 25-008, page {n})" for n in range(1, 6))


def screen(**options) -> FormScreen:
    return FormScreen(PdfLoader(), QuestionnaireParser(), **options)


def refusal(data: bytes, **options) -> str:
    with pytest.raises(Refused) as refused:
        screen(**options).screen("upload.pdf", data)
    return str(refused.value)


def test_a_form_is_accepted_with_its_questions():
    accepted = screen().screen("form.pdf", tiny_pdf(*FORM))
    assert accepted.document.name == "form.pdf" and len(accepted.document.pages) == 2
    assert [r.label for r in accepted.extraction.requirements] == ["Q1", "Q2", "Q3"]


def test_what_is_not_a_readable_pdf_is_refused_with_the_reason():
    assert refusal(b"hello, I am a text file") == "This is not a PDF."
    assert refusal(b"") == "This is not a PDF."
    assert refusal(b"%PDF-1.4 and then nothing a reader can use") == "This PDF is damaged or password-protected."
    assert refusal(tiny_pdf(*FORM), largest=100).startswith("This file is larger than")
    assert refusal(tiny_pdf("")) == "This PDF has no text to read. It may be a scan."


def test_a_policy_is_sent_to_the_library_and_prose_is_not_a_form():
    assert refusal(tiny_pdf(POLICY)) == "This is policy GG.1503. Add it under Policies instead."
    assert refusal(tiny_pdf(PROSE)).startswith("No questions found.")
    assert refusal(tiny_pdf(STATEMENTS + "\n" + PROSE)).startswith("No questions found.")  # reference lines, but nothing is asked


REAL = Path("data")


@pytest.mark.skipif(not (REAL / "forms").exists(), reason="the sample files are not in the repository")
def test_the_real_form_is_accepted_and_the_real_guide_is_not():
    form = next((REAL / "forms").glob("*.pdf"))
    assert len(screen().screen(form.name, form.read_bytes()).extraction.requirements) == 64
    guide = next((REAL / "guides").glob("*.pdf"))
    assert refusal(guide.read_bytes()).startswith("No questions found.")
