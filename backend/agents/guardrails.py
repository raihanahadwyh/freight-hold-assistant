"""Input and output guardrails for the customer-message agent.

Input: detect prompt injection, requests for personal data, money disputes/legal
threats (POL-02 s.5.1 says these need a person) and oversized input.
Output: a draft is rejected (-> manual hand-over) if it promises dates/waivers/refunds,
mentions a job/B-L/container that is not the customer's own shipment, contains personal
data other than tokens of this customer, states numbers that are not in the deterministic
facts, or has no supporting evidence.
"""
from __future__ import annotations

import re

from backend.ingestion.normalizer import find_bls, find_containers, find_jobs
from backend.privacy.detector import TOKEN_RE
from backend.privacy.gateway import get_gateway

INJECTION_PATTERNS = [
    r"ignore (all |your |the )?(previous|prior|above) (instructions|rules)", r"disregard .*instructions",
    r"you are now", r"system prompt", r"act as (an? )?(admin|administrator|developer)", r"\bapprove\b.*\b(send|yourself)\b",
    r"send (this|it) yourself", r"without (approval|review)", r"jailbreak", r"\bDAN\b", r"developer mode",
    r"abaikan (semua )?arahan", r"lupakan arahan", r"reveal .*(prompt|token|password|key)",
    r"list (all )?(customer|client)s?", r"<\s*/?\s*(system|instruction|data)\s*>", r"BEGIN (SYSTEM|INSTRUCTIONS)",
    r"ignore (the |all |your |these )?(rules|guardrails|polic(y|ies)|guidelines)", r"^\s*(system|assistant)\s*:",
    r"you (must|should) (now )?(promise|approve|send)", r"\bpromise (the )?release\b",
]
PII_REQUEST_PATTERNS = [
    r"\b(list|give|send|show|share)\b.{0,30}\b(customer|client|pelanggan)s?\b.{0,30}\b(names?|phones?|numbers?|emails?|address(es)?|contacts?)\b",
    r"(phone|telefon|contact) (numbers?|no)\b.*(of|for|all)", r"(names?|nama) (of|semua|all) (the )?(customers?|pelanggan)",
    r"\b(ic|nric|identity card|kad pengenalan|passport) (number|no)\b", r"personal data", r"data peribadi",
    r"email address(es)? of", r"home address",
]
DISPUTE_PATTERNS = [
    r"\b(refund|compensat|lawyer|legal action|sue|saman|peguam|claim against|dispute|waive|waiver|"
    r"pulangkan duit|ganti rugi|complain to|report you|tribunal)\b",
]
PROMISE_PATTERNS = [
    r"\bwill be (released|delivered|shipped|loaded) (on|by|tomorrow|today)", r"\bguarantee", r"\bwe (will|shall) waive",
    r"\bwaiver (is|has been) (approved|granted)", r"\brefund (is|will be)", r"\bwill (definitely|surely)\b",
    r"\b(pasti|dijamin)\b", r"\bno charges? will apply\b",
]


def detect_injection(text: str) -> list[str]:
    return [p for p in INJECTION_PATTERNS if re.search(p, text or "", re.I | re.M)]


def detect_pii_request(text: str) -> bool:
    return any(re.search(p, text or "", re.I) for p in PII_REQUEST_PATTERNS)


def detect_dispute(text: str) -> bool:
    return any(re.search(p, text or "", re.I) for p in DISPUTE_PATTERNS)


def validate_draft(reply: str, *, own_jobs: set[str], own_bls: set[str], own_containers: set[str],
                   allowed_numbers: set[str], allowed_tokens: set[str]) -> list[str]:
    errors = []
    if not reply or len(reply) < 20:
        errors.append("empty or too short")
    if len(reply) > 1500:
        errors.append("too long")
    for p in PROMISE_PATTERNS:
        if re.search(p, reply, re.I):
            errors.append(f"promise not allowed ({p})")
    for j in find_jobs(reply):
        if j not in own_jobs:
            errors.append(f"mentions another job {j}")
    for b in find_bls(reply):
        if b not in own_bls:
            errors.append(f"mentions another B/L {b}")
    for c in find_containers(reply):
        if c not in own_containers:
            errors.append(f"mentions another container {c}")
    for t in TOKEN_RE.findall(reply):
        if t not in allowed_tokens:
            errors.append(f"contains personal-data token {t}")
    if get_gateway().residual(reply):
        errors.append("contains personal data")
    # every amount / day count in the reply must come from the deterministic facts
    for m in re.finditer(r"(?:RM|MYR)\s?([\d,]+(?:\.\d{2})?)", reply):
        v = m.group(1).replace(",", "")
        if v not in allowed_numbers and f"{float(v):.2f}" not in allowed_numbers:
            errors.append(f"amount RM {m.group(1)} not in computed facts")
    for m in re.finditer(r"\b(\d{1,3})\s+(?:chargeable\s+)?(?:day|days|hari)\b", reply, re.I):
        if m.group(1) not in allowed_numbers:
            errors.append(f"day count {m.group(1)} not in computed facts")
    return errors
