"""Find the policy passages most likely to answer a requirement."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Collection, Iterable
from typing import Protocol

from readily.core.verify import squash
from readily.domain import Document, Passage
from readily.infra.store import Store

_STOPWORDS = frozenset(
    "a an and any are as at be been by can do does for from has have if in is it its may must not of on or "
    "p&p p&ps shall should state states stated than that the their them then there these they this to under "
    "upon was were when where whether which who will with would".split()
)


def search_words(text: str) -> list[str]:
    """The words of a text that are worth searching for, in order, each once."""
    return list(dict.fromkeys(w for w in re.findall(r"[a-z0-9]+", text.lower()) if len(w) > 2 and w not in _STOPWORDS))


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
        match = self.match_expression(query)
        if not match:
            return []
        candidates = self._store.search_passages(match, limit * 5)
        return [p for p in candidates if self.applies(p.document_id)][:limit]

    def match_expression(self, query: str) -> str:
        return " OR ".join(f'"{word}"' for word in search_words(query)[: self._max_terms])

    def applies(self, document_id: str) -> bool:
        document = self._store.document(document_id)
        programs = document.policy.programs if document and document.policy else frozenset()
        return not programs or bool(programs & self._programs)


class SentenceRetriever:
    """Finds passages by their best-matching sentence, then adds the usual passage search.

    A passage of several thousand characters ranks low when one sentence in it is exactly right and
    the rest is about something else. Searching the commitments finds that sentence, with endings
    folded ("notifications" finds "notification", "notified" finds "notify"), and the passage it sits in is returned. Half of what is returned may come this way; the
    rest is the passage search as before, so nothing it finds is lost.
    """

    name = "search by sentence"  # recorded on each finding it helped produce

    def __init__(self, inner: KeywordRetriever, store: Store):
        self._inner = inner
        self._store = store

    def search(self, query: str, limit: int) -> list[Passage]:
        match = self._inner.match_expression(query)
        sentences = [c for c in self._store.search_commitments(match, limit * 5) if self._inner.applies(c.document_id)] if match else []
        by_sentence: list[Passage] = []
        for commitment in sentences:
            home = next((p for p in self._store.passages_of(commitment.document_id) if p.page == commitment.page and squash(commitment.text) in squash(p.text)), None)
            if home and home not in by_sentence:
                by_sentence.append(home)
        found = by_sentence[: (limit + 1) // 2]
        return (found + [p for p in self._inner.search(query, limit) if p not in found])[:limit]


class PinnedPolicies:
    """The policies the analyst expects the answers in.

    They are read whole for every requirement, so a sentence two pages on, or one that search
    would have missed, is still in front of the model. A pin names a policy by its number, so it
    always resolves to the current revision and never to a retired one.
    """

    def __init__(self, store: Store, numbers: Collection[str]):
        self._store = store
        self._numbers = tuple(dict.fromkeys(numbers))

    def documents(self) -> list[Document]:
        found = (self._store.current_revision(number) for number in self._numbers)
        return [document for document in found if document]

    def passages(self) -> list[Passage]:
        """Every searchable passage of the pinned policies, in reading order."""
        return [passage for document in self.documents() for passage in self._store.passages_of(document.id)]

    def missing(self) -> list[str]:
        """Pinned numbers the library does not hold."""
        return [number for number in self._numbers if self._store.current_revision(number) is None]


def likely_policies(texts: Iterable[str], retriever: Retriever, per_text: int = 4) -> Counter[str]:
    """For each policy document, how many of `texts` it turns up for. Plain search, no model."""
    votes: Counter[str] = Counter()
    for text in texts:
        votes.update({passage.document_id for passage in retriever.search(text, per_text)})
    return votes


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
