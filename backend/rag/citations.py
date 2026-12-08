"""Citation objects, page links and validation.

A citation is valid only if it points at a chunk that was actually retrieved for this
answer, the page matches that chunk, and (if a clause is given) the clause exists in the
chunk. Links are backend URLs, never filesystem paths.
"""
from __future__ import annotations

import re

from backend.core.config import get_settings
from backend.rag.retriever import Hit


LINK_TTL_SECONDS = 900


def sign(doc: str, page: int, exp: int) -> str:
    import hashlib
    import hmac

    return hmac.new(get_settings().session_secret.encode(), f"{doc}|{page}|{exp}".encode(),
                    hashlib.sha256).hexdigest()[:32]


def page_link(document_id: str, page: int, version: str | None = None) -> str:
    """Backend viewer URL (never a filesystem path), signed and valid for 15 minutes so it
    opens directly in the browser for the staff member it was issued to."""
    import time

    base = get_settings().api_base_url.rstrip("/")
    doc = f"{document_id}-v{version}" if version else document_id
    exp = int(time.time()) + LINK_TTL_SECONDS
    return f"{base}/documents/{doc}/pages/{page}?exp={exp}&sig={sign(doc, page, exp)}"


def citation_for(h: Hit, clause: str | None = None) -> dict:
    return {
        "chunk_id": h.chunk_id, "document_id": h.document_id, "document_name": h.document_name,
        "file_name": h.file_name, "version": h.version, "section": clause or h.section,
        "section_title": h.section_title, "page_number": h.page_number, "collection": h.collection,
        "source_type": "procedure" if h.collection == "current_procedures" else "closed_case",
        "link": page_link(h.document_id, h.page_number, h.version),
    }


def validate_citations(cites: list[dict], retrieved: list[Hit]) -> tuple[list[dict], list[str]]:
    by_id = {h.chunk_id: h for h in retrieved}
    ok, errors = [], []
    for c in cites:
        h = by_id.get(c.get("chunk_id"))
        if h is None:
            errors.append(f"citation to unretrieved chunk {c.get('chunk_id')}")
            continue
        if int(c.get("page_number", h.page_number)) != h.page_number:
            errors.append(f"wrong page for {h.chunk_id}")
            continue
        sec = str(c.get("section") or h.section or "")
        clauses = (h.meta or {}).get("clauses") or []
        if re.fullmatch(r"\d+\.\d+", sec) and clauses and sec not in clauses:
            errors.append(f"clause {sec} not in {h.chunk_id}")
            continue
        if h.collection == "current_procedures" and not h.version:
            errors.append(f"procedure chunk without version {h.chunk_id}")
            continue
        ok.append(citation_for(h, sec if re.fullmatch(r"\d+\.\d+", sec) else None))
    return ok, errors
