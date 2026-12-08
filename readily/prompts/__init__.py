"""Prompt text lives in the files beside this module, so wording changes are not code changes."""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from pathlib import Path
from string import Template

from readily.domain import Passage, Requirement

_HERE = Path(__file__).parent
_ASSESS = (_HERE / "assess.md").read_text()
_EXTRACT = (_HERE / "extract.md").read_text()
_SPLIT = (_HERE / "split.md").read_text()
_JUDGE = (_HERE / "judge.md").read_text()
_CHANCES = (_HERE / "chances.md").read_text()
_SECOND_LOOK = (_HERE / "second_look.md").read_text()
_CONFLICT_LOOK = (_HERE / "conflict_look.md").read_text()

VERSION = hashlib.sha256((_SPLIT + _ASSESS + _EXTRACT).encode()).hexdigest()[:12]


def split(requirement: Requirement) -> str:
    return Template(_SPLIT).substitute(requirement=requirement.text)


def assess(requirement: Requirement, claims: Sequence[str], passages: Sequence[Passage]) -> str:
    numbered = "\n".join(f"{number}. {claim}" for number, claim in enumerate(claims, start=1))
    shown = "\n\n".join(f"[document_id: {p.document_id} | page: {p.page} | {p.section}]\n{p.text}" for p in passages)
    return Template(_ASSESS).substitute(
        requirement=requirement.text, claims=numbered, passages=shown or "(none found)"
    )


def extract(passage: Passage) -> str:
    return Template(_EXTRACT).substitute(section=passage.section or "front matter", page=passage.page, text=passage.text)


def judge(requirement: Requirement, answer: str, passages: Sequence[Passage]) -> str:
    shown = "\n\n".join(f"[document_id: {p.document_id} | page: {p.page} | {p.section}]\n{p.text}" for p in passages)
    return Template(_JUDGE).substitute(requirement=requirement.text, answer=answer, passages=shown or "(none)")


def chances(question: str, sentences: Sequence[str]) -> str:
    numbered = "\n".join(f"{number}. {sentence}" for number, sentence in enumerate(sentences, start=1))
    return Template(_CHANCES).substitute(question=question, sentences=numbered)


def second_look(requirement: Requirement, claim: str, passage: Passage, sentence: str) -> str:
    return Template(_SECOND_LOOK).substitute(requirement=requirement.text, claim=claim, passage=_marked(passage, sentence))


def conflict_look(requirement: Requirement, claim: str, passage: Passage, sentence: str) -> str:
    return Template(_CONFLICT_LOOK).substitute(requirement=requirement.text, claim=claim, passage=_marked(passage, sentence))


def _marked(passage: Passage, sentence: str) -> str:
    """The passage with one sentence set off, under its document id and page."""
    text = " ".join(passage.text.split()).replace(sentence, f">>> {sentence} <<<", 1)
    return f"[document_id: {passage.document_id} | page: {passage.page} | {passage.section}]\n{text}"
