"""SQLite persistence. No other module contains SQL, and this one contains no rules."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable
from functools import lru_cache
from pathlib import Path
from typing import Any

from readily.codec import decode, encode
from readily.domain import Decision, Document, Finding, Passage

_SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, policy_number TEXT, current INTEGER NOT NULL, body TEXT NOT NULL
);
CREATE VIRTUAL TABLE IF NOT EXISTS passages USING fts5(
    text, document_id UNINDEXED, page UNINDEXED, section UNINDEXED
);
CREATE TABLE IF NOT EXISTS extractions (document_id TEXT PRIMARY KEY, body TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS findings (
    requirement_id TEXT PRIMARY KEY, library_state TEXT NOT NULL, body TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS decisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT, requirement_id TEXT NOT NULL, body TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS pins (document_id TEXT NOT NULL, policy_number TEXT NOT NULL, PRIMARY KEY (document_id, policy_number));
CREATE TABLE IF NOT EXISTS terms (term TEXT NOT NULL, equivalent TEXT NOT NULL, PRIMARY KEY (term, equivalent));
"""


class Store:
    def __init__(self, path: Path | str = ":memory:"):
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.executescript(_SCHEMA)
        self.document = lru_cache(maxsize=512)(self._document)

    # Documents

    def save_document(self, document: Document, *, current: bool = True) -> None:
        number = document.policy.number if document.policy else None
        with self._db:
            self._db.execute(
                "INSERT OR REPLACE INTO documents VALUES (?, ?, ?, ?, ?)",
                (document.id, document.name, number, current, _dump(document)),
            )
        self.document.cache_clear()

    def _document(self, document_id: str) -> Document | None:
        row = self._db.execute("SELECT body FROM documents WHERE id = ?", (document_id,)).fetchone()
        return _load(Document, row[0]) if row else None

    def has_document(self, document_id: str) -> bool:
        return self._db.execute("SELECT 1 FROM documents WHERE id = ?", (document_id,)).fetchone() is not None

    def current_revision(self, policy_number: str) -> Document | None:
        row = self._db.execute(
            "SELECT body FROM documents WHERE policy_number = ? AND current = 1", (policy_number,)
        ).fetchone()
        return _load(Document, row[0]) if row else None

    def current_policies(self) -> list[Document]:
        rows = self._db.execute(
            "SELECT body FROM documents WHERE policy_number IS NOT NULL AND current = 1 ORDER BY policy_number"
        )
        return [_load(Document, body) for (body,) in rows]

    def is_current(self, document_id: str) -> bool:
        row = self._db.execute("SELECT current FROM documents WHERE id = ?", (document_id,)).fetchone()
        return bool(row and row[0])

    def retire(self, document_id: str) -> None:
        """Take a revision out of search. Its record and pages are kept."""
        with self._db:
            self._db.execute("UPDATE documents SET current = 0 WHERE id = ?", (document_id,))
            self._db.execute("DELETE FROM passages WHERE document_id = ?", (document_id,))

    # Passages

    def index_passages(self, passages: Iterable[Passage]) -> None:
        with self._db:
            self._db.executemany(
                "INSERT INTO passages (text, document_id, page, section) VALUES (?, ?, ?, ?)",
                [(p.text, p.document_id, p.page, p.section) for p in passages],
            )

    def passages_of(self, document_id: str) -> list[Passage]:
        """A document's searchable passages, in reading order."""
        rows = self._db.execute(
            "SELECT document_id, page, section, text FROM passages WHERE document_id = ? ORDER BY rowid", (document_id,)
        )
        return [Passage(document_id, page, section, text) for document_id, page, section, text in rows]

    def search_passages(self, match: str, limit: int) -> list[Passage]:
        """Best matches first, for a full-text `match` expression."""
        rows = self._db.execute(
            "SELECT document_id, page, section, text FROM passages WHERE passages MATCH ? "
            "ORDER BY bm25(passages) LIMIT ?",
            (match, limit),
        )
        return [Passage(document_id, page, section, text) for document_id, page, section, text in rows]

    # Extractions, findings, decisions

    def save_extraction(self, document_id: str, extraction: Any) -> None:
        with self._db:
            self._db.execute("INSERT OR REPLACE INTO extractions VALUES (?, ?)", (document_id, _dump(extraction)))

    def extraction(self, document_id: str, kind: type) -> Any | None:
        row = self._db.execute("SELECT body FROM extractions WHERE document_id = ?", (document_id,)).fetchone()
        return _load(kind, row[0]) if row else None

    def reviews(self) -> list[Document]:
        """Documents that have been read into requirements, newest first."""
        rows = self._db.execute(
            "SELECT d.body FROM extractions e JOIN documents d ON d.id = e.document_id ORDER BY e.rowid DESC"
        )
        return [_load(Document, body) for (body,) in rows]

    def save_finding(self, finding: Finding, library_state: str) -> None:
        with self._db:
            self._db.execute(
                "INSERT OR REPLACE INTO findings VALUES (?, ?, ?)",
                (finding.requirement_id, library_state, _dump(finding)),
            )

    def finding(self, requirement_id: str) -> tuple[Finding, str] | None:
        """The stored finding and the library state it was produced under."""
        row = self._db.execute(
            "SELECT body, library_state FROM findings WHERE requirement_id = ?", (requirement_id,)
        ).fetchone()
        return (_load(Finding, row[0]), row[1]) if row else None

    def record_decision(self, decision: Decision) -> None:
        """Append only. Earlier decisions for the same requirement are kept as history."""
        with self._db:
            self._db.execute(
                "INSERT INTO decisions (requirement_id, body) VALUES (?, ?)",
                (decision.requirement_id, _dump(decision)),
            )

    def decisions(self, requirement_id: str) -> list[Decision]:
        """Oldest first; the last one is in force."""
        rows = self._db.execute("SELECT body FROM decisions WHERE requirement_id = ? ORDER BY id", (requirement_id,))
        return [_load(Decision, body) for (body,) in rows]

    # Pins

    def save_pins(self, document_id: str, numbers: Iterable[str]) -> None:
        """Replace the policies pinned to a review."""
        with self._db:
            self._db.execute("DELETE FROM pins WHERE document_id = ?", (document_id,))
            self._db.executemany("INSERT OR IGNORE INTO pins VALUES (?, ?)", [(document_id, n) for n in numbers])

    def pins(self, document_id: str) -> list[str]:
        rows = self._db.execute("SELECT policy_number FROM pins WHERE document_id = ? ORDER BY rowid", (document_id,))
        return [number for (number,) in rows]

    # Terms

    def save_term(self, term: str, equivalent: str) -> None:
        with self._db:
            self._db.execute("INSERT OR IGNORE INTO terms VALUES (?, ?)", (term, equivalent))

    def terms(self) -> list[tuple[str, str]]:
        return self._db.execute("SELECT term, equivalent FROM terms").fetchall()


def _dump(value: Any) -> str:
    return json.dumps(encode(value))


def _load(kind: type, body: str) -> Any:
    return decode(kind, json.loads(body))
