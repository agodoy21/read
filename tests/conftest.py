from __future__ import annotations

from datetime import date

import pytest

from readily.core.ingest import Sectioner
from readily.core.library import Library
from readily.domain import Document, PolicyHeader
from readily.infra.store import Store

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
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 3 0 R >> >> /Contents {5 + 2 * index} 0 R >>"
        )
        objects.append(f"<< /Length {len(text)} >>\nstream\n{text}\nendstream")

    out, offsets = b"%PDF-1.4\n", []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n{body}\nendobj\n".encode("latin-1")
    table = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode() + b"".join(f"{offset:010d} 00000 n \n".encode() for offset in offsets)
    return out + f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{table}\n%%EOF\n".encode()
