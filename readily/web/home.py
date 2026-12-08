"""The home page, and the three small addresses the pages and the host ask."""

from __future__ import annotations

from fastapi import APIRouter, Request

from readily.web import guides, reviews
from readily.web.services import At

router = APIRouter()
UNDER_WAY = 4  # how many Guides, and how many questionnaires, the home page lists; the rest are on their own pages


@router.get("/")
def home(request: Request, at: At, note: str = "", refused: str = ""):
    policies, forms = at.library.current(), reviews.questionnaires(at)
    return at.render(
        request,
        "home.html",
        {
            "note": note,
            "refused": refused,  # why the last upload was not taken as a form
            "commitments": sum(at.store.commitment_counts().values()),
            "guides": guides.totals(at, UNDER_WAY),
            "policies": len(policies),
            "medi_cal": sum("Medi-Cal" in p.policy.programs for p in policies),
            # The newest few of each are on the page; every one of them is a click away.
            "reviews": forms[:UNDER_WAY],
            "asked": {"forms": len(forms), "questions": sum(f[1] for f in forms), "decided": sum(f[3] for f in forms)},
        },
    )


@router.get("/healthz", include_in_schema=False)
def health(at: At):
    """For the host: the app is up and its database answers."""
    at.store.version()
    return {"ok": True}


@router.get("/changes", include_in_schema=False)
def changes(at: At):
    """A mark that moves whenever anything is written. A page that shows counts asks for it, and loads its counts again when it has moved."""
    return {"version": "-".join(map(str, at.store.version()))}


@router.get("/activity", include_in_schema=False)
def activity(at: At):
    """Everything under way and lately ended: the one place a page learns how background work is going."""
    return {"tasks": at.activity.tasks()}
