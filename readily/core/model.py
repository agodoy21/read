"""The interface every writing model fits.

The rules depend on this and never on a vendor, so tests use a fake and the vendor can
change without touching them. The real client is `readily.infra.claude`.
"""

from __future__ import annotations

from typing import Protocol, TypeVar

from readily.errors import ReadilyError

T = TypeVar("T")


class LanguageModel(Protocol):
    name: str  # recorded on every finding it produces

    def ask(self, prompt: str, answer: type[T]) -> T:
        """Return the model's reply parsed into `answer`. Raises if it does not fit."""


class ModelError(ReadilyError):
    """The model could not give a usable reply. The message says why and what to do."""
