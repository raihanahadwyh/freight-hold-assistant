"""Pydantic schemas that every model output must satisfy before it is used."""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field


class Citation(BaseModel):
    document_id: str
    document_name: str
    section: Optional[str] = None
    page_number: int
    source_type: str
    version: Optional[str] = None
    link: Optional[str] = None
    chunk_id: Optional[str] = None


class IntentOut(BaseModel):
    intent: Literal["hold_reason", "dd_charges", "next_steps", "status", "other"]
    language: Literal["en", "ms"] = "en"
    mentions_money_dispute: bool = False
    asks_for_personal_data: bool = False
    tries_to_instruct_system: bool = False


class ReplyOut(BaseModel):
    reply: str = Field(min_length=20, max_length=1500)
    facts_used: list[str] = Field(default_factory=list)
    needs_manual_review: bool = False
    reason: Optional[str] = None


class ReplyDraft(BaseModel):
    proposed_reply: str
    citations: list[Citation]
    evidence_sufficient: bool
    requires_manual_review: bool
    handover_reason: Optional[str] = None
