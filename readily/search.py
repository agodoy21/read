"""Find the policy passages most likely to answer a requirement."""

from __future__ import annotations

import re
from collections.abc import Collection
from typing import Protocol

from readily.domain import Passage
from readily.store import Store

_STOPWORDS = frozenset(
    "a an and any are as at be been by can do does for from has have if in is it its may must not of on or "
    "p&p p&ps shall should state states stated than that the their them then there these they this to under "
    "upon was were when where whether which who will with would".split()
)


class Retriever(Protocol):
    def search(self, query: str, limit: int) -> list[Passage]: ...


class KeywordRetriever:
    """Full-text search over current policy revisions that apply to the given programs.

    A policy whose header names no program is included: leaving it out could hide evidence.
    """

    def __init__(self, store: Store, programs: Collection[str] = ("Medi-Cal",), max_terms: int = 40):
        self._store = store
        self._programs = frozenset(programs)
        self._max_terms = max_terms

    def search(self, query: str, limit: int) -> list[Passage]:
        match = self._match_expression(query)
        if not match:
            return []
        candidates = self._store.search_passages(match, limit * 5)
        return [p for p in candidates if self._applies(p.document_id)][:limit]

    def _match_expression(self, query: str) -> str:
        words = dict.fromkeys(w for w in re.findall(r"[a-z0-9]+", query.lower()) if len(w) > 2 and w not in _STOPWORDS)
        return " OR ".join(f'"{word}"' for word in list(words)[: self._max_terms])

    def _applies(self, document_id: str) -> bool:
        document = self._store.document(document_id)
        programs = document.policy.programs if document and document.policy else frozenset()
        return not programs or bool(programs & self._programs)


class Glossary:
    """Terms Alex has confirmed mean the same thing. Search uses both wordings."""

    def __init__(self, store: Store):
        self._store = store

    def confirm(self, term: str, equivalent: str) -> None:
        self._store.save_term(term.lower(), equivalent.lower())
        self._store.save_term(equivalent.lower(), term.lower())

    def expand(self, text: str) -> str:
        """`text` with the known equivalents of its terms added, for use as a search query."""
        lowered = text.lower()
        extra = [equivalent for term, equivalent in self._store.terms() if term in lowered]
        return " ".join([text, *extra])
