"""Which models the app uses, and how hard it works them. The one place to change that.

A key is a secret, so it stays in the environment (.env). Everything else about a model is a
decision about the app, so it lives here, in code, where a change is reviewed and kept in history.
The model clients take these values through their constructors; none of them reads a default of its own.
"""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path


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

# Where the app keeps what it must not lose: the database, and the files under data/. On her own
# machine that is the folder it is run from. On a server it is the disk, named by READILY_HOME.
HOME = Path(os.environ.get("READILY_HOME", "."))
DATABASE = HOME / "readily.sqlite"
DATA = HOME / "data"
FORMS = DATA / "forms"
LABELS = DATA / "labels"
ANSWER_KEY = LABELS / "hospice.csv"
EVAL = DATA / "eval"  # the history of evaluations, the cut-offs, the second reader's notes
CUTOFFS = EVAL / "cutoffs.json"
TRIALS = DATA / "trials"


def load_keys(path: Path = Path(".env")) -> None:
    """Read KEY=value lines into the environment, without overriding what is already set."""
    if path.exists():
        for line in path.read_text().splitlines():
            key, separator, value = line.partition("=")
            if separator and not key.startswith("#"):
                os.environ.setdefault(key.strip(), value.strip())


def current_commit() -> str:
    """The commit the code is at, recorded on every measurement so a number can be traced to its code."""
    found = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, check=False)
    return found.stdout.strip() or "unknown"
