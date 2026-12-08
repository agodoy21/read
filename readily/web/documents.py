"""A document as it was read: one page, the whole of it, or its PDF."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse

from readily.core.verify import find_ignoring_layout
from readily.web.services import At

router = APIRouter()


def split_at(text: str, quote: str) -> tuple[str, str, str]:
    """The page as (before, quote, after), with the quote in the page's own wording.

    A quote arrives in two forms: as the verifier returned it, which is the page's wording already, or as a
    sentence with its line breaks taken out, which is how a commitment is kept. Both are found the same way.
    """
    found = (quote if quote in text else find_ignoring_layout(quote, text)) if quote else None
    if not found:
        return text, "", ""
    start = text.find(found)
    return text[:start], found, text[start + len(found) :]


@router.get("/documents/{document_id}/pages/{number}")
def page(request: Request, at: At, document_id: str, number: int, quote: str = ""):
    document = at.store.document(document_id)
    text = document.page(number) if document else None
    if text is None:
        raise HTTPException(404, "no such page")
    return at.render(request, "page.html", {"document": document, "number": number, "parts": split_at(text, quote), "has_file": at.file_of(document) is not None})


@router.get("/documents/{document_id}/pages")
def whole(request: Request, at: At, document_id: str, quote: str = "", page: int = 0):
    """A whole document, page after page, as extracted. A sentence asked for is marked where it stands."""
    document = at.store.document(document_id)
    if document is None:
        raise HTTPException(404, "no such document")
    sheets, marked = [], 0
    for number, text in enumerate(document.pages, start=1):
        parts = split_at(text, quote if not marked and page in (0, number) else "")  # marked once, where it first stands
        marked = number if parts[1] else marked
        sheets.append((number, parts))
    return at.render(request, "document.html", {"document": document, "sheets": sheets, "marked": marked, "has_file": at.file_of(document) is not None})


@router.get("/documents/{document_id}/file")
def file(at: At, document_id: str):
    document = at.store.document(document_id)
    path = at.file_of(document) if document else None
    if path is None:
        raise HTTPException(404, "the file is not on this machine")
    return FileResponse(path, media_type="application/pdf")
