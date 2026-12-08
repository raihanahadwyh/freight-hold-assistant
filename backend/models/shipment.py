from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import JSON, Boolean, Date, DateTime, ForeignKey, Integer, Numeric, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from backend.core.database import Base


class Shipment(Base):
    __tablename__ = "shipments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    job_no: Mapped[str] = mapped_column(String(16), unique=True, index=True)
    direction: Mapped[str] = mapped_column(String(8))            # import / export
    bl_no: Mapped[str | None] = mapped_column(String(32), index=True, nullable=True)
    vessel: Mapped[str | None] = mapped_column(String(64), nullable=True)
    voyage: Mapped[str | None] = mapped_column(String(16), nullable=True)
    eta_etd: Mapped[date | None] = mapped_column(Date, nullable=True)
    legacy_status: Mapped[str] = mapped_column(String(8))
    customer_id: Mapped[int | None] = mapped_column(ForeignKey("customers.id"), nullable=True)
    carrier_code: Mapped[str | None] = mapped_column(String(8), nullable=True)
    terminal: Mapped[str | None] = mapped_column(String(64), nullable=True)
    goods_description: Mapped[str | None] = mapped_column(String(128), nullable=True)
    hs_code: Mapped[str | None] = mapped_column(String(16), nullable=True)
    link_warnings: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class Container(Base):
    __tablename__ = "containers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    shipment_id: Mapped[int] = mapped_column(ForeignKey("shipments.id", ondelete="CASCADE"), index=True)
    container_no: Mapped[str] = mapped_column(String(16), index=True)
    raw_container_no: Mapped[str] = mapped_column(String(32))
    check_digit_valid: Mapped[bool] = mapped_column(Boolean, default=True)
    size: Mapped[str | None] = mapped_column(String(4), nullable=True)
    ctype: Mapped[str | None] = mapped_column(String(4), nullable=True)
    seal: Mapped[str | None] = mapped_column(String(16), nullable=True)
    discharge_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    gate_out: Mapped[date | None] = mapped_column(Date, nullable=True)
    gate_in: Mapped[date | None] = mapped_column(Date, nullable=True)
    empty_return: Mapped[date | None] = mapped_column(Date, nullable=True)


class Charge(Base):
    __tablename__ = "charges"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    shipment_id: Mapped[int] = mapped_column(ForeignKey("shipments.id", ondelete="CASCADE"), index=True)
    line_no: Mapped[int] = mapped_column(Integer)
    code: Mapped[str] = mapped_column(String(8))
    description: Mapped[str] = mapped_column(String(128))
    currency: Mapped[str] = mapped_column(String(4))
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    invoice_no: Mapped[str | None] = mapped_column(String(16), nullable=True)
    posted: Mapped[date | None] = mapped_column(Date, nullable=True)


class CustomsDeclaration(Base):
    __tablename__ = "customs_declarations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    shipment_id: Mapped[int] = mapped_column(ForeignKey("shipments.id", ondelete="CASCADE"), index=True)
    form_type: Mapped[str] = mapped_column(String(4))
    form_no: Mapped[str] = mapped_column(String(32))
    submitted: Mapped[date | None] = mapped_column(Date, nullable=True)
    status: Mapped[str] = mapped_column(String(8))
    approved: Mapped[date | None] = mapped_column(Date, nullable=True)
    hs_code: Mapped[str | None] = mapped_column(String(16), nullable=True)
    cif_myr: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    duty_myr: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)


class Permit(Base):
    __tablename__ = "permits"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    shipment_id: Mapped[int] = mapped_column(ForeignKey("shipments.id", ondelete="CASCADE"), index=True)
    permit_type: Mapped[str] = mapped_column(String(64))
    permit_no: Mapped[str] = mapped_column(String(32))
    applied: Mapped[date | None] = mapped_column(Date, nullable=True)
    approved: Mapped[date | None] = mapped_column(Date, nullable=True)
    status: Mapped[str] = mapped_column(String(8))


class TrackerRemark(Base):
    __tablename__ = "tracker_remarks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    shipment_id: Mapped[int | None] = mapped_column(ForeignKey("shipments.id", ondelete="CASCADE"),
                                                    index=True, nullable=True)
    job_no_raw: Mapped[str] = mapped_column(String(32))
    sheet: Mapped[str] = mapped_column(String(64))
    row_no: Mapped[int] = mapped_column(Integer)
    status_raw: Mapped[str | None] = mapped_column(String(64), nullable=True)
    remark_masked: Mapped[str | None] = mapped_column(Text, nullable=True)
    containers_raw: Mapped[str | None] = mapped_column(String(256), nullable=True)
    pic_token: Mapped[str | None] = mapped_column(String(32), nullable=True)


class EmailRecord(Base):
    __tablename__ = "emails"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    file_name: Mapped[str] = mapped_column(String(64), unique=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    sender_org: Mapped[str] = mapped_column(String(32))          # carrier / customs / customer / internal ...
    from_token: Mapped[str] = mapped_column(String(32))
    to_token: Mapped[str] = mapped_column(String(32))
    subject_masked: Mapped[str] = mapped_column(Text)
    body_masked: Mapped[str] = mapped_column(Text)
    linked_jobs: Mapped[list] = mapped_column(JSON, default=list)
    link_method: Mapped[str] = mapped_column(String(32), default="none")
    sha256: Mapped[str] = mapped_column(String(64))
    is_shipment_related: Mapped[bool] = mapped_column(Boolean, default=False)
