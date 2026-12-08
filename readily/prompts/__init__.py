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
