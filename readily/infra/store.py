"""SQLite persistence. No other module contains SQL, and this one contains no rules."""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Iterable
from functools import lru_cache
from pathlib import Path
from typing import Any

from readily.domain import Binds, Commitment, Decision, Document, Finding, Guide, Passage, Tags, Verdict
from readily.infra.codec import decode, encode

_SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, policy_number TEXT, current INTEGER NOT NULL, body TEXT NOT NULL
);
CREATE VIRTUAL TABLE IF NOT EXISTS passages USING fts5(
    text, document_id UNINDEXED, page UNINDEXED, section UNINDEXED
);
CREATE VIRTUAL TABLE IF NOT EXISTS commitments USING fts5(
    text, id UNINDEXED, document_id UNINDEXED, page UNINDEXED, section UNINDEXED, binds UNINDEXED, measured UNINDEXED,
    tokenize='porter unicode61'
);
CREATE TABLE IF NOT EXISTS extractions (document_id TEXT PRIMARY KEY, body TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS findings (
    requirement_id TEXT PRIMARY KEY, library_state TEXT NOT NULL, body TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS decisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT, requirement_id TEXT NOT NULL, body TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS pins (document_id TEXT NOT NULL, policy_number TEXT NOT NULL, PRIMARY KEY (document_id, policy_number));
CREATE TABLE IF NOT EXISTS tags (key TEXT PRIMARY KEY, body TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS chances (key TEXT PRIMARY KEY, chance REAL NOT NULL);
CREATE TABLE IF NOT EXISTS guides (document_id TEXT PRIMARY KEY, body TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS terms (term TEXT NOT NULL, equivalent TEXT NOT NULL, PRIMARY KEY (term, equivalent));
"""


class _Database:
    """One SQLite connection that many threads may share.

    Each statement has the connection to itself and its rows are read before the next begins;
    a `with` block holds it until the write is committed.
    """

    def __init__(self, path: Path | str):
        self._connection = sqlite3.connect(path, check_same_thread=False)
        self._turn = threading.RLock()

    def execute(self, sql: str, values: Iterable[Any] = ()) -> list[tuple]:
        with self._turn:
            return self._connection.execute(sql, tuple(values)).fetchall()

    def one(self, sql: str, values: Iterable[Any] = ()) -> tuple | None:
        return next(iter(self.execute(sql, values)), None)

    def executemany(self, sql: str, rows: Iterable[Iterable[Any]]) -> None:
        with self._turn:
            self._connection.executemany(sql, rows)

    @property
    def changes(self) -> int:
        return self._connection.total_changes

    def executescript(self, sql: str) -> None:
        with self._turn:
            self._connection.executescript(sql)

    def __enter__(self) -> _Database:
        self._turn.acquire()
        self._connection.__enter__()
        return self

    def __exit__(self, *error: Any) -> None:
        try:
            self._connection.__exit__(*error)
        finally:
            self._turn.release()


class Store:
    def __init__(self, path: Path | str = ":memory:"):
        self._db = _Database(path)
        self._read: dict[tuple[str, type], tuple[str, Any]] = {}  # each reading as stored, and as parsed from that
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
        row = self._db.one("SELECT body FROM documents WHERE id = ?", (document_id,))
        return _load(Document, row[0]) if row else None

    def policy_number(self, document_id: str) -> str | None:
        """The number of the policy a revision belongs to, or None when it is not a policy on file."""
        document = self.document(document_id)
        return document.policy.number if document and document.policy else None

    def has_document(self, document_id: str) -> bool:
        return self._db.one("SELECT 1 FROM documents WHERE id = ?", (document_id,)) is not None

    def current_revision(self, policy_number: str) -> Document | None:
        row = self._db.one("SELECT body FROM documents WHERE policy_number = ? AND current = 1", (policy_number,))
        return _load(Document, row[0]) if row else None

    def current_policies(self) -> list[Document]:
        rows = self._db.execute("SELECT body FROM documents WHERE policy_number IS NOT NULL AND current = 1 ORDER BY policy_number")
        return [_load(Document, body) for (body,) in rows]

    def is_current(self, document_id: str) -> bool:
        row = self._db.one("SELECT current FROM documents WHERE id = ?", (document_id,))
        return bool(row and row[0])

    def retire(self, document_id: str) -> None:
        """Take a revision out of search. Its record and pages are kept."""
        with self._db:
            self._db.execute("UPDATE documents SET current = 0 WHERE id = ?", (document_id,))
            self._db.execute("DELETE FROM passages WHERE document_id = ?", (document_id,))
            self._db.execute("DELETE FROM commitments WHERE document_id = ?", (document_id,))

    # Passages

    def index_passages(self, passages: Iterable[Passage]) -> None:
        with self._db:
            self._db.executemany(
                "INSERT INTO passages (text, document_id, page, section) VALUES (?, ?, ?, ?)",
                [(p.text, p.document_id, p.page, p.section) for p in passages],
            )

    def passages_of(self, document_id: str) -> list[Passage]:
        """A document's searchable passages, in reading order."""
        rows = self._db.execute("SELECT document_id, page, section, text FROM passages WHERE document_id = ? ORDER BY rowid", (document_id,))
        return [Passage(document_id, page, section, text) for document_id, page, section, text in rows]

    def search_passages(self, match: str, limit: int) -> list[Passage]:
        """Best matches first, for a full-text `match` expression."""
        rows = self._db.execute(
            "SELECT document_id, page, section, text FROM passages WHERE passages MATCH ? ORDER BY bm25(passages) LIMIT ?",
            (match, limit),
        )
        return [Passage(document_id, page, section, text) for document_id, page, section, text in rows]

    # Commitments: a policy revision's sentences, searchable one by one, with word forms folded

    _COMMITMENT = "id, document_id, page, section, text, binds, measured"

    def index_commitments(self, commitments: Iterable[Commitment]) -> None:
        with self._db:
            self._db.executemany(
                "INSERT INTO commitments (text, id, document_id, page, section, binds, measured) VALUES (?, ?, ?, ?, ?, ?, ?)",
                [(c.text, c.id, c.document_id, c.page, c.section, c.binds.value, int(c.measured)) for c in commitments],
            )

    def commitments_of(self, document_id: str) -> list[Commitment]:
        """A revision's commitments, in reading order."""
        rows = self._db.execute(f"SELECT {self._COMMITMENT} FROM commitments WHERE document_id = ? ORDER BY rowid", (document_id,))
        return [_commitment(row) for row in rows]

    def search_commitments(self, match: str, limit: int) -> list[Commitment]:
        """Best-matching sentences first, for a full-text `match` expression."""
        rows = self._db.execute(f"SELECT {self._COMMITMENT} FROM commitments WHERE commitments MATCH ? ORDER BY bm25(commitments) LIMIT ?", (match, limit))
        return [_commitment(row) for row in rows]

    def clear_commitments(self) -> None:
        with self._db:
            self._db.execute("DELETE FROM commitments")

    def commitment_counts(self) -> dict[str, int]:
        """How many commitments each revision holds."""
        return dict(self._db.execute("SELECT document_id, count(*) FROM commitments GROUP BY document_id"))

    # Extractions, findings, decisions

    def save_extraction(self, document_id: str, extraction: Any) -> None:
        with self._db:
            self._db.execute("INSERT OR REPLACE INTO extractions VALUES (?, ?)", (document_id, _dump(extraction)))

    def extraction(self, document_id: str, kind: type) -> Any | None:
        """A stored reading. It is parsed once: the same stored text gives the same record again, and a record cannot be changed."""
        row = self._db.one("SELECT body FROM extractions WHERE document_id = ?", (document_id,))
        if row is None:
            return None
        kept = self._read.get((document_id, kind))
        if kept is None or kept[0] != row[0]:
            kept = self._read[document_id, kind] = (row[0], _load(kind, row[0]))
        return kept[1]

    def version(self) -> tuple[int, int]:
        """A number pair that changes whenever the database does, by this connection or by another program.

        The key for remembering a computed view: while it is the same, the view is still true.
        """
        return self._db.one("PRAGMA data_version")[0], self._db.changes

    def found(self) -> dict[str, Verdict]:
        """What the tool found for every assessed requirement, in one query."""
        return {identity: Verdict(verdict) for identity, verdict in self._db.execute("SELECT requirement_id, json_extract(body, '$.verdict') FROM findings")}

    def decided(self) -> dict[str, Verdict]:
        """Her decision in force for every decided requirement, in one query. A later decision replaces an earlier one."""
        rows = self._db.execute("SELECT requirement_id, json_extract(body, '$.verdict') FROM decisions ORDER BY id")
        return {identity: Verdict(verdict) for identity, verdict in rows}

    def read_into_requirements(self) -> set[str]:
        """The ids of the documents that have been read into requirements: forms and Guides alike."""
        return {document_id for (document_id,) in self._db.execute("SELECT document_id FROM extractions")}

    def findings(self) -> list[Finding]:
        """Every stored finding."""
        return [_load(Finding, body) for (body,) in self._db.execute("SELECT body FROM findings")]

    def findings_citing(self, document_id: str) -> list[Finding]:
        """The stored findings that quote this revision."""
        rows = self._db.execute("SELECT body FROM findings WHERE body LIKE ?", (f"%{document_id}%",))
        return [_load(Finding, body) for (body,) in rows]

    def revisions(self, policy_number: str) -> list[Document]:
        """Every revision of a policy on file, newest first."""
        rows = self._db.execute("SELECT body FROM documents WHERE policy_number = ?", (policy_number,))
        return sorted((_load(Document, body) for (body,) in rows), key=lambda document: document.policy.revised, reverse=True)

    def reviews(self) -> list[Document]:
        """Forms that have been read into questions, newest first. A Guide is not a review."""
        rows = self._db.execute("SELECT d.body FROM extractions e JOIN documents d ON d.id = e.document_id WHERE e.document_id NOT IN (SELECT document_id FROM guides) ORDER BY e.rowid DESC")
        return [_load(Document, body) for (body,) in rows]

    # Guides and letters

    def save_guide(self, guide: Guide) -> None:
        with self._db:
            self._db.execute("INSERT OR REPLACE INTO guides VALUES (?, ?)", (guide.document_id, _dump(guide)))

    def guide(self, document_id: str) -> Guide | None:
        row = self._db.one("SELECT body FROM guides WHERE document_id = ?", (document_id,))
        return _load(Guide, row[0]) if row else None

    def guide_pages(self) -> dict[str, int]:
        """How many pages each Guide has, without loading its text."""
        rows = self._db.execute("SELECT id, json_array_length(body, '$.pages') FROM documents WHERE id IN (SELECT document_id FROM guides)")
        return dict(rows)

    def guides(self) -> list[Guide]:
        """Every Guide on file, newest first, replaced ones included."""
        return [_load(Guide, body) for (body,) in self._db.execute("SELECT body FROM guides ORDER BY rowid DESC")]

    def save_finding(self, finding: Finding, library_state: str) -> None:
        with self._db:
            self._db.execute(
                "INSERT OR REPLACE INTO findings VALUES (?, ?, ?)",
                (finding.requirement_id, library_state, _dump(finding)),
            )

    def finding(self, requirement_id: str) -> tuple[Finding, str] | None:
        """The stored finding and the library state it was produced under."""
        row = self._db.one("SELECT body, library_state FROM findings WHERE requirement_id = ?", (requirement_id,))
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

    # Chances a decision model has given, kept so the same question is never asked twice

    def chance(self, key: str) -> float | None:
        row = self._db.one("SELECT chance FROM chances WHERE key = ?", (key,))
        return row[0] if row else None

    def keep_chance(self, key: str, chance: float) -> None:
        with self._db:
            self._db.execute("INSERT OR REPLACE INTO chances VALUES (?, ?)", (key, chance))

    # Tags a decision model gave a sentence when it was loaded

    def tags(self, key: str) -> Tags | None:
        row = self._db.one("SELECT body FROM tags WHERE key = ?", (key,))
        return _load(Tags, row[0]) if row else None

    def keep_tags(self, key: str, tags: Tags) -> None:
        with self._db:
            self._db.execute("INSERT OR REPLACE INTO tags VALUES (?, ?)", (key, _dump(tags)))

    def tagged(self) -> int:
        return self._db.one("SELECT count(*) FROM tags")[0]

    # Terms

    def save_term(self, term: str, equivalent: str) -> None:
        with self._db:
            self._db.execute("INSERT OR IGNORE INTO terms VALUES (?, ?)", (term, equivalent))

    def terms(self) -> list[tuple[str, str]]:
        return self._db.execute("SELECT term, equivalent FROM terms")


def _commitment(row: tuple) -> Commitment:
    identity, document_id, page, section, text, binds, measured = row
    return Commitment(identity, document_id, int(page), section, text, Binds(binds), bool(int(measured)))


def _dump(value: Any) -> str:
    return json.dumps(encode(value))


def _load(kind: type, body: str) -> Any:
    return decode(kind, json.loads(body))
