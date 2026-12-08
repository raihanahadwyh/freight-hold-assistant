from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column

from backend.core.database import Base


class Customer(Base):
    """A customer company (party). Names live in the token vault; this table only
    keeps the legacy party id and pseudonymous tokens."""
    __tablename__ = "customers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    party_id: Mapped[str] = mapped_column(String(16), unique=True, index=True)
    customer_token: Mapped[str] = mapped_column(String(32), unique=True)   # e.g. [ORG_3f9a1c]
    party_type: Mapped[str] = mapped_column(String(16))                   # LOCAL / OVERSEAS
    country: Mapped[str] = mapped_column(String(4))
    is_sole_proprietor: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class TelegramLink(Base):
    """Verified link between a Telegram chat and a customer. Created only by an admin.

    The raw chat id is stored encrypted; lookups use a keyed hash. The model only ever
    sees `chat_token`."""
    __tablename__ = "telegram_links"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id"))
    chat_id_hash: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    chat_id_enc: Mapped[str] = mapped_column(String(512))
    chat_token: Mapped[str] = mapped_column(String(32), unique=True)
    contact_token: Mapped[str | None] = mapped_column(String(32), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    linked_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    linked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    verification_note: Mapped[str] = mapped_column(String(256), default="")
