"""Parse .eml files: headers, plain-text body, forwarded blocks, identifiers.

Signature blocks (name, title, phones, e-mail) are cut off: they add nothing to the
investigation and are pure personal data (data minimisation). Names and addresses in
headers are harvested into the known-entity dictionary so they can be masked wherever
they appear later.
"""
from __future__ import annotations

import email
import hashlib
import re
from dataclasses import dataclass, field
from datetime import datetime
from email import policy
from email.utils import getaddresses, parsedate_to_datetime
from pathlib import Path

from backend.ingestion.normalizer import find_bls, find_containers, find_jobs

SIG_RE = re.compile(r"\n\s*(?:Best regards|Regards|Thanks(?: and regards)?|Terima kasih|Sincerely)\s*,?\s*\n",
                    re.I)
VESSEL_VOY_RE = re.compile(
    r"\b((?:PELICAN|ORCHID|MERIDIAN|TANJUNG)\s+[A-Z]+)\s+(?:V\.)?\s?(\d{2}[NSEW])\b")

ORG_BY_DOMAIN = {
    "selatbestari.example": "internal",
    "pelican-agency.example": "carrier", "orchid-agency.example": "carrier",
    "meridian-agency.example": "carrier", "tanjung-agency.example": "carrier",
    "terminalops.example": "terminal", "depot-klang.example": "depot",
    "srirakyat.example": "haulier", "misc.example": "other",
}


@dataclass
class ParsedEmail:
    file_name: str
    sha256: str
    sent_at: datetime | None
    from_name: str
    from_addr: str
    to_name: str
    to_addr: str
    sender_org: str
    subject: str
    body: str                   # signature removed; still contains personal data -> mask before use
    signature: str
    forwarded_from: str | None
    jobs: list[str] = field(default_factory=list)
    bls: list[str] = field(default_factory=list)
    containers: list[str] = field(default_factory=list)
    vessel_voyages: list[str] = field(default_factory=list)


def parse_eml(path: Path) -> ParsedEmail:
    raw = path.read_bytes()
    msg = email.message_from_bytes(raw, policy=policy.default)
    part = msg.get_body(preferencelist=("plain",))
    body = part.get_content() if part else ""
    m = SIG_RE.search("\n" + body)
    signature = ""
    if m:
        cut = m.start() - 1 if m.start() > 0 else 0
        signature = body[cut:]
        body = body[:cut]
    (fn, fa), = getaddresses([msg.get("From", "")]) or [("", "")]
    (tn, ta), = getaddresses([msg.get("To", "")]) or [("", "")]
    try:
        sent = parsedate_to_datetime(msg.get("Date"))
    except Exception:
        sent = None
    domain = fa.split("@")[-1].lower() if "@" in fa else ""
    org = ORG_BY_DOMAIN.get(domain, "customer" if domain else "unknown")
    fwd = None
    fm = re.search(r"-+\s*Forwarded message\s*-+\s*\nFrom:\s*(.+)", body)
    if fm:
        fwd = fm.group(1).strip()
        if "SMK" in fwd or "Customs" in fwd:
            org = "customs_via_internal"
    subject = str(msg.get("Subject", ""))
    text = subject + "\n" + body
    return ParsedEmail(
        file_name=path.name, sha256=hashlib.sha256(raw).hexdigest(), sent_at=sent,
        from_name=fn, from_addr=fa, to_name=tn, to_addr=ta, sender_org=org, subject=subject,
        body=body.strip(), signature=signature, forwarded_from=fwd,
        jobs=find_jobs(text), bls=find_bls(text), containers=find_containers(text),
        vessel_voyages=[f"{v} {voy}" for v, voy in VESSEL_VOY_RE.findall(text.upper())],
    )


def signature_entities(sig: str) -> list[tuple[str, str]]:
    """Personal data found in a signature block (for the known-entity dictionary)."""
    out = []
    lines = [ln.strip() for ln in sig.splitlines() if ln.strip()]
    if len(lines) >= 2:
        out.append((lines[1], "PERSON"))          # line after "Best regards,"
    for ln in lines:
        for ph in re.findall(r"\+?\d[\d\s\-]{7,}\d", ln):
            out.append((ph.strip(), "PHONE"))
        for em in re.findall(r"[\w.+-]+@[\w.-]+", ln):
            out.append((em, "EMAIL"))
    return out
