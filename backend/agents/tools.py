"""Narrow tools the agent may call. Each tool checks ownership itself: a tool never
returns data about a shipment that does not belong to the ticket's verified customer,
and its 'not found' answer is identical whether the shipment exists or not.
There is no SQL tool, no file tool, no vault tool and no send tool."""
from __future__ import annotations

from sqlalchemy.orm import Session

from backend.models import Shipment
from backend.rag import retriever
from backend.rag.citations import citation_for
from backend.services import shipment_service as ss


class NotAuthorised(Exception):
    pass


def search_shipment(db: Session, customer_id: int | None, identifiers: str) -> list[Shipment]:
    if customer_id is None:
        return []
    return [s for s in ss.search(db, identifiers) if s.customer_id == customer_id]


def _owned(db: Session, customer_id: int | None, shipment_id: int) -> Shipment:
    s = db.get(Shipment, shipment_id)
    if s is None or customer_id is None or s.customer_id != customer_id:
        raise NotAuthorised("shipment not available for this customer")
    return s


def get_shipment_investigation(db: Session, customer_id: int | None, shipment_id: int) -> dict:
    return ss.investigate(db, _owned(db, customer_id, shipment_id))


def calculate_dd(db: Session, customer_id: int | None, shipment_id: int, investigation: dict | None = None) -> dict:
    return ss.dd_for_shipment(db, _owned(db, customer_id, shipment_id), investigation)


def search_current_procedures(query: str, k: int = 4) -> list[dict]:
    hits = retriever.search(query, "current_procedures", k=k)
    return [{"chunk_id": h.chunk_id, "text": h.text, "score": h.score, "citation": citation_for(h)} for h in hits]


def procedure_section(doc_code: str, section_title_contains: str) -> dict | None:
    """Fetch a specific section of the CURRENT version of a procedure (e.g. 'Documents required')."""
    from sqlalchemy import select

    from backend.core.database import SessionLocal
    from backend.models import RagChunk

    db = SessionLocal()
    try:
        row = db.execute(select(RagChunk).where(
            RagChunk.document_id == doc_code, RagChunk.collection == "current_procedures", RagChunk.is_current,
            RagChunk.section_title.ilike(f"%{section_title_contains}%")).order_by(RagChunk.page_number)).scalars().first()
        if not row:
            return None
        h = retriever.Hit(row.chunk_id, row.collection, row.document_id, row.document_name, row.file_name, row.version,
                          row.section, row.section_title, row.page_number, row.masked_text, row.meta or {})
        return {"chunk_id": h.chunk_id, "text": h.text, "clauses": (row.meta or {}).get("clauses", []),
                "citation": citation_for(h), "hit": h}
    finally:
        db.close()


def search_closed_cases(query: str, k: int = 2) -> list[dict]:
    from backend.rag.answer import similar_cases

    return similar_cases(query, k)
