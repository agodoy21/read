"""Which models the app uses, and how hard it works them. The one place to change that.

A key is a secret, so it stays in the environment (.env). Everything else about a model is a
decision about the app, so it lives here, in code, where a change is reviewed and kept in history.
The model clients take these values through their constructors; none of them reads a default of its own.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class WritingModel:
    """The model that reads policies, splits requirements into claims and offers quotes."""

    name: str = "claude-opus-5-5"
    effort: str = "high"
    stand_in_effort: str = "low"  # the effort it works at when it stands in for the decision model
    max_tokens: int = 16000


@dataclass(frozen=True)
class DecisionChoice:
    """The model that rates yes-or-no questions about a sentence.

    `jev-latest` follows the newest release. Name a dated release to keep the cut-offs steady:
    a rating is remembered by model name, so a new name is rated afresh.
    """

    name: str = "jev-latest"
    workers: int = 8  # sentences rated at once


@dataclass(frozen=True)
class Settings:
    writer: WritingModel = WritingModel()
    decider: DecisionChoice = DecisionChoice()
    review_workers: int = 4  # questions a review started from the web pages assesses at once


SETTINGS = Settings()
