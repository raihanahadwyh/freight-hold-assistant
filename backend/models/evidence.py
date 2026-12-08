from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import JSON, Date, DateTime, ForeignKey, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from backend.core.database import Base


class Evidence(Base):
    """One dated, sourced fact about a shipment. `masked_excerpt` never holds personal data."""
    __tablename__ = "evidence"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    evidence_id: Mapped[str] = mapped_column(String(48), unique=True, index=True)
    shipment_id: Mapped[int] = mapped_column(ForeignKey("shipments.id", ondelete="CASCADE"), index=True)
    source_type: Mapped[str] = mapped_column(String(16))      # email / tracker / export / document
    source_ref: Mapped[str] = mapped_column(String(128))      # file name, sheet!row, table:key
    document_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    page_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    field: Mapped[str | None] = mapped_column(String(64), nullable=True)
    event_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    event_type: Mapped[str] = mapped_column(String(48))       # e.g. customs_hs_query, released, eta_notice
    cause_code: Mapped[str | None] = mapped_column(String(48), nullable=True)
    signal: Mapped[str] = mapped_column(String(16), default="info")  # cause / resolution / info / vague
    party: Mapped[str | None] = mapped_column(String(32), nullable=True)
    masked_excerpt: Mapped[str] = mapped_column(Text)
    verification_status: Mapped[str] = mapped_column(String(16), default="verified")  # verified/uncertain/conflicting
    link_method: Mapped[str] = mapped_column(String(32), default="job_no")
    source_hash: Mapped[str] = mapped_column(String(64), default="")
    details: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class DDCalculation(Base):
    __tablename__ = "dd_calculations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    shipment_id: Mapped[int] = mapped_column(ForeignKey("shipments.id", ondelete="CASCADE"), index=True)
    calculation_inputs: Mapped[dict] = mapped_column(JSON)
    calculation_result: Mapped[dict] = mapped_column(JSON)
    tariff_reference: Mapped[str] = mapped_column(String(64))
    calculated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    calculated_by: Mapped[int | None] = mapped_column(Integer, nullable=True)
    notes: Mapped[str] = mapped_column(Text, default="")
