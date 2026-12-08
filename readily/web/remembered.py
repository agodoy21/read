"""A computed view, kept until the database changes.

The home page and the lists count across every Guide and every questionnaire. With a hundred of each
that is too much to redo on every visit, and nothing in it changes until something is written.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TypeVar

from readily.infra.store import Store

T = TypeVar("T")


class Remembered:
    def __init__(self, store: Store):
        self._store = store
        self._kept: dict[str, tuple[tuple[int, int], object]] = {}

    def __call__(self, name: str, compute: Callable[[], T]) -> T:
        """`compute()`, or what it gave last time if nothing has been written since."""
        version = self._store.version()
        if name not in self._kept or self._kept[name][0] != version:
            self._kept[name] = (version, compute())
        return self._kept[name][1]
