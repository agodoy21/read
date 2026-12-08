from __future__ import annotations

from datetime import date

import pytest

from readily.domain import Document, PolicyHeader
from readily.ingest import Sectioner
from readily.library import Library
from readily.store import Store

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
