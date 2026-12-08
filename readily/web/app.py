"""The web app, put together. Nothing here is a page: each kind of page has its own module, and this joins them.

    home        the home page, and the small addresses pages and the host ask
    reviews     a questionnaire or a Guide checked against the policies, row by row
    guides      Guides and letters, and the obligations read from them
    policies    the policy library as a list
    commitments one policy sentence by sentence, and the search across all of them
    documents   a page, a whole document, or its PDF

The pages are rendered on the server; there is no front-end project.
"""

from __future__ import annotations

from collections.abc import Callable, Collection
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from readily import wiring
from readily.config import DATA, SETTINGS
from readily.core.answers import cite
from readily.core.commitments import quoted_by
from readily.core.guides import Shelf
from readily.core.review import ComplianceReview
from readily.infra.store import Store
from readily.web import commitments, documents, guides, home, policies, reviews
from readily.web.activity import Activity
from readily.web.errors import add_error_pages
from readily.web.readings import GuideReader, Readings
from readily.web.remembered import Remembered
from readily.web.runs import Runs, form_review, guide_reader
from readily.web.services import Services

HERE = Path(__file__).parent


def create_app(
    store: Store,
    data: Path = DATA,
    review: Callable[[str], ComplianceReview] | None = None,
    parts: Collection[str] = (),
    workers: int = SETTINGS.review_workers,
    reader: Callable[[], GuideReader] | None = None,
) -> FastAPI:
    """The app over one store. `review` and `reader` stand in for the real models, which is how the tests run it."""
    app = FastAPI(title="Readily · Every answer, proven on the page")
    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
    pages = Jinja2Templates(directory=HERE / "templates")
    pages.env.globals.update(
        cite=lambda citation: cite(store, citation),
        asset=asset,
        commitment_of=lambda citation: next(iter(quoted_by(store.commitments_of(citation.document_id), citation)), None),
    )

    library = wiring.library(store)
    library.fill_commitments()  # a library loaded before commitments existed is read into them now; it takes under a second
    activity = Activity()
    app.state.services = Services(
        store=store,
        data=data,
        pages=pages,
        library=library,
        shelf=Shelf(store),
        runs=Runs(store, review or (lambda document_id: form_review(store, library, document_id, parts)), workers, activity=activity),
        readings=Readings(store, reader or (lambda: guide_reader(store)), activity),
        activity=activity,
        remembered=Remembered(store),
        workers=workers,
        real_models=review is None,
    )

    add_error_pages(app, pages)
    app.middleware("http")(always_current)
    for part in (home, reviews, guides, policies, commitments, documents):
        app.include_router(part.router)
    return app


async def always_current(request: Request, call_next):
    """A page shows counts that change, so a browser must ask for it again: on Back, and every other time."""
    response = await call_next(request)
    if not request.url.path.startswith("/static"):
        response.headers["Cache-Control"] = "no-store"
    return response


def asset(name: str) -> str:
    """A static file's address, changing whenever the file does, so a browser never shows a stale copy."""
    return f"/static/{name}?v={int((HERE / 'static' / name).stat().st_mtime)}"
