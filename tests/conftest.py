"""What the tests share: small policies, a fake model, fakes for the reviewer and the Guide reader, and real tiny PDFs."""

from __future__ import annotations

import time
from datetime import date
from urllib.parse import unquote

import pytest
from fastapi.testclient import TestClient

from readily.core.ingest import Sectioner
from readily.core.library import Library
from readily.core.sources import Extraction, SectionResult, obliging
from readily.domain import Citation, Document, PolicyHeader, Requirement
from readily.infra.store import Store
from readily.web.runs import NO_KEY

HOSPICE_PAGE = """Page 1 of 2

Policy: GG.1503
Title: Hospice Coverage

I. PURPOSE

To clarify hospice benefit coverage.

II. POLICY

A. The plan shall provide hospice services upon Member election, within 24 hours of the request.

B. Members who elect hospice remain enrolled in the plan.

IX. GLOSSARY

Hospice: a programme of palliative care that the plan shall never be judged by.
"""


def policy(number: str, text: str, revised: date = date(2024, 9, 1), programs=("Medi-Cal",), extra: str = "") -> Document:
    header = PolicyHeader(number, f"Title of {number}", frozenset(programs), revised)
    return Document(id=f"{number}-{revised.isoformat()}{extra}", name=f"{number}.pdf", pages=(text,), policy=header)


class FakeModel:
    """Returns whatever the test queued, and records the prompts it was sent."""

    name = "fake"

    def __init__(self, *replies):
        self.replies = list(replies)
        self.prompts = []

    def ask(self, prompt, answer):
        self.prompts.append(prompt)
        reply = self.replies.pop(0)
        assert isinstance(reply, answer), f"test queued {type(reply).__name__}, code asked for {answer.__name__}"
        return reply


@pytest.fixture
def store() -> Store:
    return Store()


@pytest.fixture
def library(store: Store) -> Library:
    return Library(store, Sectioner(keep=("PURPOSE", "POLICY", "PROCEDURE")))


@pytest.fixture
def hospice(library: Library) -> Document:
    document = policy("GG.1503", HOSPICE_PAGE)
    library.add(document)
    return document


def tiny_pdf(*pages: str) -> bytes:
    """A real, minimal PDF holding these pages of plain text, for tests that need bytes a PDF reader accepts."""

    def escaped(line: str) -> str:
        return line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    kids = " ".join(f"{4 + 2 * index} 0 R" for index in range(len(pages)))
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    for index, page in enumerate(pages):
        text = "BT /F1 10 Tf 12 TL 40 760 Td " + " ".join(f"({escaped(line)}) Tj T*" for line in page.split("\n")) + " ET"
        objects.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 3 0 R >> >> /Contents {5 + 2 * index} 0 R >>")
        objects.append(f"<< /Length {len(text)} >>\nstream\n{text}\nendstream")

    out, offsets = b"%PDF-1.4\n", []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n{body}\nendobj\n".encode("latin-1")
    table = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode() + b"".join(f"{offset:010d} 00000 n \n".encode() for offset in offsets)
    return out + f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{table}\n%%EOF\n".encode()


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
                Requirement(f"{document.id[:8]}-{index}-{n}", sentence, "DHCS" if sentence.startswith("DHCS") else "plan", Citation(document.id, passage.page, sentence), label=f"p{passage.page}·{n}")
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


def no_key(document_id: str):
    """Stands in for the reviewer when no model key is set."""
    raise RuntimeError(NO_KEY)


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
