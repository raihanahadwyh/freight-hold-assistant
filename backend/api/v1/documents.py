"""Document metadata and page viewer.

The viewer never takes a path from the user: it looks the document up by id in the
database and resolves the file under the configured source folder, then renders the
requested page to PNG. Procedures/cases are rendered as-is (they are indexed masked;
the original PDF is company material). Shipment documents: masked text for every
authorised role; the original page image only for roles with documents.view_original,
never for ID documents, and every view is audited.
"""
import io
from pathlib import Path

import pymupdf
from fastapi import APIRouter, Depends, HTTPException, Path as PathParam, Query, Request
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.core.config import get_settings
from backend.core.database import get_db
from backend.core.dependencies import audit, current_user
from backend.core.permissions import has_perm
from backend.models import Document, DocumentPage, User

router = APIRouter(prefix="/documents", tags=["documents"])


def _resolve(doc: Document) -> Path:
    s = get_settings()
    base = {"procedure": s.company_dir / "procedures", "closed_case": s.company_dir / "closed_cases",
            "shipment_doc": s.exports_dir / "documents"}[doc.source_kind]
    p = (base / doc.source_file).resolve()
    if base.resolve() not in p.parents:            # defence against path traversal via DB content
        raise HTTPException(400, "invalid document location")
    if not p.exists():
        raise HTTPException(404, "file not available")
    return p


DOC_ID_RE = __import__("re").compile(r"^[A-Za-z0-9][A-Za-z0-9\-]{0,47}$")


def _get(db: Session, doc_id: str) -> Document:
    if not DOC_ID_RE.fullmatch(doc_id or ""):
        raise HTTPException(422, "invalid document id")
    d = db.execute(select(Document).where(Document.doc_id == doc_id)).scalar_one_or_none()
    if d is None:
        raise HTTPException(404, "document not found")
    return d


@router.get("/{doc_id}")
def meta(doc_id: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if not has_perm(user.role, "documents.view_masked"):
        raise HTTPException(403, "insufficient permission")
    d = _get(db, doc_id)
    return {"doc_id": d.doc_id, "doc_type": d.doc_type, "source_kind": d.source_kind, "file": d.source_file,
            "pages": [d.page_start, d.page_end], "privacy_status": d.privacy_status, "fields": d.extracted,
            "warnings": d.warnings}


@router.get("/{doc_id}/pages/{page}/text")
def page_text(doc_id: str, page: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if not has_perm(user.role, "documents.view_masked"):
        raise HTTPException(403, "insufficient permission")
    d = _get(db, doc_id)
    row = db.execute(select(DocumentPage).where(DocumentPage.source_file == d.source_file,
                                                DocumentPage.page_no == page)).scalars().first()
    audit(db, user, "document_view_masked", "document", f"{doc_id}:{page}")
    return {"doc_id": doc_id, "page": page, "masked_text": row.masked_text if row else None}


def _optional_user(request: Request, db: Session):
    from backend.core.dependencies import _token
    from backend.core.security import session_user

    return session_user(db, _token(request) or "")


@router.get("/{doc_id}/pages/{page}")
def page_view(doc_id: str, page: int, request: Request, zoom: float = Query(1.5, ge=0.5, le=3.0),
              exp: int | None = None, sig: str | None = None, db: Session = Depends(get_db)):
    """Procedures: page image. Closed cases: masked page text (originals hold personal data).
    Shipment documents: original page image for authorised roles only (audited).
    Access: a signed citation link (procedures / closed cases only) or a staff session."""
    import hmac as _hmac
    import time

    from fastapi.responses import HTMLResponse

    from backend.models import RagChunk
    from backend.rag.citations import sign

    d = _get(db, doc_id)
    user = _optional_user(request, db)
    signed_ok = (exp is not None and sig is not None and exp > time.time() and
                 _hmac.compare_digest(sign(doc_id, page, exp), sig) and d.source_kind in ("procedure", "closed_case"))
    if not signed_ok:
        if user is None:
            raise HTTPException(401, "authentication required (or link expired)")
        if d.source_kind == "shipment_doc":
            if not has_perm(user.role, "documents.view_original") or d.contains_id_document:
                audit(db, user, "document_view_original", "document", f"{doc_id}:{page}", "denied")
                raise HTTPException(403, "original image not available for your role / identity documents are never shown")
        elif not has_perm(user.role, "rag.query"):
            raise HTTPException(403, "insufficient permission")
    if d.source_kind == "closed_case":
        rows = db.execute(select(RagChunk).where(RagChunk.document_id == doc_id, RagChunk.page_number == page)).scalars().all()
        if not rows:
            raise HTTPException(404, "page not found")
        import html
        body = "<br>".join(html.escape(r.masked_text).replace("\n", "<br>") for r in rows)
        audit(db, user, "document_view", "document", f"{doc_id}:{page}", "success", {"signed": signed_ok})
        return HTMLResponse(f"<html><head><title>{html.escape(doc_id)} p.{page}</title></head><body style='font-family:"
                            f"sans-serif;max-width:800px;margin:2em auto'><p><b>{html.escape(doc_id)} - page {page}"
                            "</b> (masked view; historical example, not a rule)</p><p>" + body + "</p></body></html>",
                            headers={"Cache-Control": "private, no-store"})
    path = _resolve(d)
    pdf = pymupdf.open(path)
    if page < 1 or page > pdf.page_count:
        raise HTTPException(404, "page out of range")
    png = pdf[page - 1].get_pixmap(matrix=pymupdf.Matrix(zoom, zoom)).tobytes("png")
    audit(db, user, "document_view_original" if d.source_kind == "shipment_doc" else "document_view", "document",
          f"{doc_id}:{page}", "success", {"signed": signed_ok})
    return Response(content=png, media_type="image/png", headers={"Cache-Control": "private, no-store"})


@router.post("/ingest", status_code=202)
def ingest(user: User = Depends(current_user), db: Session = Depends(get_db)):
    if not has_perm(user.role, "ingestion.run"):
        raise HTTPException(403, "insufficient permission")
    from backend.services import queue

    import time
    queue.enqueue(db, "ingest", f"ingest:{int(time.time() // 60)}", {"requested_by": user.id})
    db.commit()
    audit(db, user, "ingestion_requested", "ingestion", None)
    return {"status": "accepted"}
