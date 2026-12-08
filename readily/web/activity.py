"""Work under way, in one place: a review being assessed, a Guide being read.

Whatever runs in the background says so here, and one address reports all of it. Every page draws
it as one small tray that follows her around the app, so she can leave a run and still see it end.

A task is running, done, done with issues (some rows or passages could not be done) or failed (it
stopped, or never started). An ended task stays listed for a while, so she finds out how it went.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from fastapi import FastAPI

from readily.infra.store import Store

RUNNING, DONE, ISSUES, FAILED = "running", "done", "issues", "failed"
KEPT = 30 * 60  # seconds an ended task stays listed


@dataclass
class Task:
    """One piece of background work. The thread doing the work is the only one that changes it."""

    id: str  # the same work started again takes the place of its last run
    doing: str  # what it is called while it runs: "Checking", "Reading"
    did: str  # and once it has run to its end: "Checked", "Read"
    name: str  # what it is about, as she knows it
    href: str  # where to see it
    unit: str  # what is counted: "rows", "passages"
    total: int = 0
    done: int = 0
    failed: int = 0  # of those done, how many could not be done
    state: str = RUNNING
    note: str = ""  # why it failed, or what was left undone
    started: float = field(default_factory=time.time)
    ended: float | None = None
    watch: Callable[[], tuple[int, int]] | None = None  # (done, total), for work that counts itself

    def step(self, failed: bool = False) -> None:
        self.done += 1
        self.failed += failed

    def finish(self, failed: int | None = None) -> None:
        """It ran to its end. That is "done", or "issues" when some of it could not be done."""
        self._freeze()
        self.failed = self.failed if failed is None else failed
        self.state = ISSUES if self.failed else DONE
        self.note = f"{self.failed} of {self.total} {self.unit} could not be done" if self.failed else ""
        self.ended = time.time()

    def stop(self, why: str) -> None:
        """It stopped before its end, or never started."""
        self._freeze()
        self.state, self.note, self.ended = FAILED, why, time.time()

    def said(self) -> dict:
        done, total = self.watch() if self.watch else (self.done, self.total)
        return {
            "id": self.id,
            "doing": self.did if self.state in (DONE, ISSUES) else self.doing,
            "name": self.name,
            "href": self.href,
            "unit": self.unit,
            "state": self.state,
            "done": done,
            "total": total,
            "note": self.note,
            "started": int(self.started * 1000),
        }

    def _freeze(self) -> None:
        if self.watch:
            (self.done, self.total), self.watch = self.watch(), None


class Activity:
    """Every task that is running, and every one that ended a short while ago."""

    def __init__(self) -> None:
        self._tasks: dict[str, Task] = {}
        self._lock = threading.Lock()

    def start(self, id: str, doing: str, did: str, name: str, href: str, unit: str, watch: Callable[[], tuple[int, int]] | None = None) -> Task:
        task = Task(id, doing, did, name, href, unit, watch=watch)
        with self._lock:
            self._tasks[id] = task
        return task

    def tasks(self) -> list[dict]:
        """What to show: running first, then the newest. Ended tasks are dropped once they are old."""
        with self._lock:
            old = [id for id, task in self._tasks.items() if task.ended and time.time() - task.ended > KEPT]
            for id in old:
                del self._tasks[id]
            tasks = list(self._tasks.values())
        return [task.said() for task in sorted(tasks, key=lambda task: (task.state != RUNNING, -task.started))]


def name_of(store: Store, document_id: str) -> str:
    """What she calls the thing being worked on: a Guide by its short name, a form by its file name."""
    guide, document = store.guide(document_id), store.document(document_id)
    return guide.short_name if guide else document.name if document else "a review"


def add_activity_route(app: FastAPI, activity: Activity) -> None:
    @app.get("/activity", include_in_schema=False)
    def now():
        """Everything under way and lately ended, for the tray on every page."""
        return {"tasks": activity.tasks()}
