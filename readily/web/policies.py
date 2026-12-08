"""The policy library as a list, and adding to it. One policy, sentence by sentence, is in `commitments`."""

from __future__ import annotations

import logging
from collections import Counter
from pathlib import Path
from urllib.parse import quote as url_quote

from fastapi import APIRouter, Request, UploadFile
from fastapi.responses import RedirectResponse

from readily.core.ingest import PdfLoader
from readily.errors import said
from readily.web import commitments
from readily.web.services import LARGEST_UPLOAD, At

log = logging.getLogger(__name__)
router = APIRouter()


@router.get("/policies")
def policies_page(request: Request, at: At, program: str = "all", note: str = ""):
    current = at.library.current()
    medi_cal = [p for p in current if "Medi-Cal" in p.policy.programs]
    other = [p for p in current if "Medi-Cal" not in p.policy.programs]
    return at.render(
        request,
        "policies.html",
        {
            "note": note,
            "program": program,
            "policies": {"medi-cal": medi_cal, "other": other}.get(program, current),
            "commitments": at.store.commitment_counts(),
            "relied": {document_id: len(ids) for document_id, ids in commitments.relied(at).items()},
            "chips": [("all", "All", len(current)), ("medi-cal", "Medi-Cal", len(medi_cal)), ("other", "Other programs", len(other))],
        },
    )


@router.post("/policies")
def add_policies(at: At, files: list[UploadFile]):
    """Add or update policies. One file that is too large, unreadable or not a policy is skipped and named; the rest go in."""
    outcomes: Counter[str] = Counter()
    folder = at.data / "policies"
    folder.mkdir(parents=True, exist_ok=True)
    for upload in files:
        name, body = Path(upload.filename or "upload.pdf").name, upload.file.read(LARGEST_UPLOAD + 1)
        if len(body) > LARGEST_UPLOAD:
            outcomes[f"skipped (larger than {LARGEST_UPLOAD // 1_000_000} MB)"] += 1
            continue
        try:
            document = PdfLoader().read(name, body)
        except Exception as error:  # the PDF reader raises many kinds; to her they all mean this file is not a policy
            log.warning("policy upload %s could not be read: %s", name, said(error))
            outcomes["skipped (not a readable PDF)"] += 1
            continue
        if document.policy is None:
            outcomes["skipped (no policy header)"] += 1
            continue
        (folder / name).write_bytes(body)  # kept only once it is known to be a policy
        outcomes[at.library.add(document).value] += 1
    note = ", ".join(f"{count} {outcome}" for outcome, count in outcomes.items())
    log.info("policies added: %s", note or "none")
    return RedirectResponse(f"/policies?note={url_quote(note)}", 303)


@router.get("/policy-names", include_in_schema=False)
def policy_names(at: At):
    """Every current policy as "number · title", for the box where she names one."""
    return {"names": at.remembered("policy names", lambda: [f"{d.policy.number} · {d.policy.title}" for d in at.library.current()])}
