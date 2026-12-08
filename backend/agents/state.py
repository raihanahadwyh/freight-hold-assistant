from __future__ import annotations

from typing import Optional, TypedDict


class AgentState(TypedDict, total=False):
    """Graph state. Holds only masked text, tokens and ids - never personal data or vault mappings."""
    ticket_id: int
    ticket_ref: str
    masked_message: str
    language: str
    intent: Optional[str]
    flags: dict                      # injection / pii_request / dispute
    customer_id: Optional[int]
    is_linked_sender: bool
    identifiers: list
    customer_authorized: bool
    shipment_id: Optional[int]
    job_no: Optional[str]
    investigation: dict
    dd: dict
    procedure_results: list
    closed_case_results: list
    evidence_sufficient: bool
    missing_information: list
    conflicting_evidence: list
    proposed_reply: Optional[str]
    citations: list
    evidence_ids: list
    requires_manual_review: bool
    handover_reason: Optional[str]
    validation_errors: list
    model_run_id: Optional[str]
    prompt_version: Optional[str]
    trace: list
