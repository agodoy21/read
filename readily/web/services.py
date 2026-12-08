"""What every page needs, made once when the app starts.

A route asks for it by naming a parameter `at: At`. Nothing here is a route, and no route keeps state of its own.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

from fastapi import Depends, HTTPException, Request
from fastapi.templating import Jinja2Templates

from readily.core.guides import Shelf
from readily.core.library import Library
from readily.domain import Document, Requirement
from readily.infra.store import Store
from readily.web.activity import Activity
from readily.web.readings import Readings
from readily.web.remembered import Remembered
from readily.web.runs import NO_KEY, Row, Runs, rows_to_check

LARGEST_UPLOAD = 25_000_000  # bytes. A larger file is refused before it is read


@dataclass(frozen=True)
class Services:
    store: Store
    data: Path  # where uploaded files are kept
    pages: Jinja2Templates
    library: Library
    shelf: Shelf
    runs: Runs
    readings: Readings
    activity: Activity
    remembered: Remembered
    workers: int  # questions assessed at once
    real_models: bool  # the real models are in use, so a missing key is worth saying before she starts

    def no_key(self) -> str | None:
        return NO_KEY if self.real_models and not os.environ.get("ANTHROPIC_API_KEY") else None

    def render(self, request: Request, template: str, context: dict, status: int = 200):
        return self.pages.TemplateResponse(request, template, context, status_code=status)

    def requirements_of(self, document_id: str) -> list[Requirement]:
        try:
            return rows_to_check(self.store, document_id)
        except LookupError as missing:
            raise HTTPException(404, str(missing)) from missing

    def row_of(self, requirement: Requirement) -> Row:
        found = self.store.finding(requirement.id)
        return Row(requirement, found[0] if found else None, tuple(self.store.decisions(requirement.id)), self.runs.error(requirement.id), self.runs.waiting(requirement.id))

    def rows_of(self, document_id: str) -> list[Row]:
        return [self.row_of(requirement) for requirement in self.requirements_of(document_id)]

    def file_of(self, document: Document) -> Path | None:
        """The PDF a document was loaded from, if it is still under the data folder."""
        return next(iter(self.data.rglob(Path(document.name).name)), None) if self.data.exists() else None


def services(request: Request) -> Services:
    return request.app.state.services


At = Annotated[Services, Depends(services)]
