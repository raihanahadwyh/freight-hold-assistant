"""Request/response schemas (Pydantic) for the REST API."""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field


class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class LoginOut(BaseModel):
    token: str
    user: dict
    pending_reviews: int


class InvestigateIn(BaseModel):
    identifier: str = Field(min_length=3, max_length=64)
    identifier_type: Optional[Literal["job", "container", "bl", "auto"]] = "auto"
    include_timeline: bool = True
    include_documents: bool = True


class DDIn(BaseModel):
    shipment_id: int


class RagIn(BaseModel):
    question: str = Field(min_length=3, max_length=500)
    include_cases: bool = True


class ApproveIn(BaseModel):
    draft_id: int
    final_text: Optional[str] = Field(default=None, max_length=4000)
    note: str = Field(default="", max_length=1000)
    confirm_send: bool = False


class RejectIn(BaseModel):
    draft_id: int
    reason: str = Field(min_length=3, max_length=1000)


class ManualReplyIn(BaseModel):
    text: str = Field(min_length=5, max_length=4000)
    note: str = Field(default="", max_length=1000)
    confirm_send: bool = False


class ReassignIn(BaseModel):
    user_id: int


class ChatIn(BaseModel):
    question: str = Field(min_length=2, max_length=500)


class UserIn(BaseModel):
    username: str = Field(min_length=3, max_length=64, pattern=r"^[a-z0-9_.-]+$")
    full_name: str = Field(min_length=1, max_length=128)
    email: str = Field(min_length=3, max_length=256, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    role: Literal["operations", "supervisor", "admin"]
    password: str = Field(min_length=12, max_length=256)


class UserPatch(BaseModel):
    role: Optional[Literal["operations", "supervisor", "admin"]] = None
    is_active: Optional[bool] = None
    password: Optional[str] = Field(default=None, min_length=12, max_length=256)


class TelegramLinkIn(BaseModel):
    chat_id: str = Field(pattern=r"^-?\d{3,20}$")
    party_id: str = Field(pattern=r"^P\d{3,6}$")
    contact_name: Optional[str] = Field(default=None, max_length=128)
    verification_note: str = Field(default="", max_length=250)
