"""Which revision of each policy is current.

A file hash names one revision; a policy number names the policy across revisions.
For each policy number the latest revision is current, and only current revisions are searched.
"""

from __future__ import annotations

import hashlib
from enum import StrEnum
from typing import TYPE_CHECKING

from readily.core.commitments import commitments_of
from readily.core.ingest import Sectioner
from readily.domain import Document
from readily.infra.store import Store

if TYPE_CHECKING:
    from readily.core.tags import SentenceTagger


class Added(StrEnum):
    NEW = "new"  # first revision of this policy
    UNCHANGED = "unchanged"  # same bytes as one already held
    REVISION = "revision"  # at least as recent as the current one; takes over
    OLDER = "older"  # older than the current one; kept, not searched


class Library:
    def __init__(self, store: Store, sectioner: Sectioner, tagger: SentenceTagger | None = None):
        self._store = store
        self._sectioner = sectioner
        self._tagger = tagger  # optional: tags each new sentence once, as the policy is loaded

    def add(self, policy: Document) -> Added:
        if policy.policy is None:
            raise ValueError(f"{policy.name} has no policy header")
        if self._store.has_document(policy.id):
            return Added.UNCHANGED

        current = self._store.current_revision(policy.policy.number)
        if current is not None and policy.policy.revised < current.policy.revised:
            self._store.save_document(policy, current=False)
            return Added.OLDER

        if current is not None:
            self._store.retire(current.id)
        self._store.save_document(policy, current=True)
        passages = self._sectioner.passages(policy)
        self._store.index_passages(passages)
        self._store.index_commitments(commitments_of(passages))  # the same text, one sentence at a time
        if self._tagger:
            self._tagger.tag(passages)
        return Added.NEW if current is None else Added.REVISION

    def fill_commitments(self, afresh: bool = False) -> int:
        """Read into commitments every current policy that has none yet, or all of them `afresh`. Returns how many were read.

        For a library loaded before commitments existed, or after the rule for a commitment changed.
        It asks no model and takes about a second.
        """
        if afresh:
            self._store.clear_commitments()
        have = self._store.commitment_counts()
        waiting = [policy for policy in self.current() if policy.id not in have]
        for policy in waiting:
            self._store.index_commitments(commitments_of(self._sectioner.passages(policy)))
        return len(waiting)

    def current(self) -> list[Document]:
        """The latest revision of every policy."""
        return self._store.current_policies()

    def is_current(self, document_id: str) -> bool:
        return self._store.is_current(document_id)

    def state(self) -> str:
        """Changes whenever the set of current revisions changes."""
        ids = sorted(policy.id for policy in self.current())
        return hashlib.sha256("".join(ids).encode()).hexdigest()[:16]
