from __future__ import annotations

from datetime import date, datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import JSON, Boolean, Date, DateTime, Float, ForeignKey, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from backend.core.database import Base


class Document(Base):
    """A logical document. A scanned bundle PDF produces several Document rows sharing
    `source_file`, each with its own page range."""
    __tablename__ = "documents"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    doc_id: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    source_kind: Mapped[str] = mapped_column(String(16))     # shipment_doc / procedure / closed_case
    source_file: Mapped[str] = mapped_column(String(128), index=True)
    doc_type: Mapped[str] = mapped_column(String(24))        # BL, INV, PL, K1, K2, PERMIT, DO, NOTICE, ID_CARD, ...
    page_start: Mapped[int] = mapped_column(Integer, default=1)
    page_end: Mapped[int] = mapped_column(Integer, default=1)
    sha256: Mapped[str] = mapped_column(String(64))
    is_scanned: Mapped[bool] = mapped_column(Boolean, default=False)
    privacy_status: Mapped[str] = mapped_column(String(24), default="masked")   # masked / blocked_id_document
    contains_id_document: Mapped[bool] = mapped_column(Boolean, default=False)
    shipment_id: Mapped[int | None] = mapped_column(ForeignKey("shipments.id", ondelete="SET NULL"),
                                                    nullable=True, index=True)
    link_method: Mapped[str | None] = mapped_column(String(32), nullable=True)
    link_confidence: Mapped[str | None] = mapped_column(String(16), nullable=True)
    extracted: Mapped[dict] = mapped_column(JSON, default=dict)     # masked structured fields
    warnings: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class DocumentPage(Base):
    __tablename__ = "document_pages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_file: Mapped[str] = mapped_column(String(128), index=True)
    page_no: Mapped[int] = mapped_column(Integer)
    doc_id: Mapped[str | None] = mapped_column(String(32), index=True, nullable=True)
    ocr_used: Mapped[bool] = mapped_column(Boolean, default=False)
    rotation_applied: Mapped[int] = mapped_column(Integer, default=0)
    ocr_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    masked_text: Mapped[str] = mapped_column(Text, default="")
    image_findings: Mapped[dict] = mapped_column(JSON, default=dict)   # faces/signature/handwriting/id_card


class ProcedureVersion(Base):
    __tablename__ = "procedure_versions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    doc_code: Mapped[str] = mapped_column(String(16), index=True)
    version: Mapped[str] = mapped_column(String(8))
    title: Mapped[str] = mapped_column(String(128))
    effective_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    superseded_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    status: Mapped[str] = mapped_column(String(16))
    is_current: Mapped[bool] = mapped_column(Boolean, default=False)
    file_name: Mapped[str] = mapped_column(String(128))
    sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    needs_review: Mapped[bool] = mapped_column(Boolean, default=False)
    review_note: Mapped[str] = mapped_column(String(256), default="")


class RagChunk(Base):
    __tablename__ = "rag_chunks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    chunk_id: Mapped[str] = mapped_column(String(48), unique=True, index=True)
    collection: Mapped[str] = mapped_column(String(32), index=True)  # current_procedures / historical_closed_cases / superseded_procedures
    document_id: Mapped[str] = mapped_column(String(32), index=True)   # SOP-IMP-04 / CC-2025-003
    document_name: Mapped[str] = mapped_column(String(128))
    file_name: Mapped[str] = mapped_column(String(128))
    version: Mapped[str | None] = mapped_column(String(8), nullable=True)
    section: Mapped[str | None] = mapped_column(String(16), nullable=True)
    section_title: Mapped[str | None] = mapped_column(String(128), nullable=True)
    page_number: Mapped[int] = mapped_column(Integer)
    is_current: Mapped[bool] = mapped_column(Boolean, default=True)
    masked_text: Mapped[str] = mapped_column(Text)
    embedding = mapped_column(Vector(256), nullable=True)
    meta: Mapped[dict] = mapped_column(JSON, default=dict)


class DocumentMismatch(Base):
    """Result of deterministic cross-document comparison, computed on protected raw values
    during ingestion; only masked values are stored."""
    __tablename__ = "document_mismatches"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    shipment_id: Mapped[int] = mapped_column(ForeignKey("shipments.id", ondelete="CASCADE"), index=True)
    field: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(24))      # confirmed / possible / ocr_uncertain / missing / match
    severity: Mapped[str] = mapped_column(String(16), default="info")   # high / medium / low / info
    doc_a: Mapped[str] = mapped_column(String(32))
    page_a: Mapped[int | None] = mapped_column(Integer, nullable=True)
    value_a: Mapped[str] = mapped_column(String(256))
    doc_b: Mapped[str] = mapped_column(String(32))
    page_b: Mapped[int | None] = mapped_column(Integer, nullable=True)
    value_b: Mapped[str] = mapped_column(String(256))
    note: Mapped[str] = mapped_column(Text, default="")
