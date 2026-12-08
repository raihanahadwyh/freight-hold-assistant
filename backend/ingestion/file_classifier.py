"""Classify files and pages.

File level: validate extension *and* magic bytes, size limit, reject anything that is
not an expected type (safe file handling). Page level: decide the document type of a
page from its (possibly noisy OCR) text.
"""
from __future__ import annotations

import re
from pathlib import Path

from rapidfuzz import fuzz

MAGIC = {".pdf": b"%PDF-", ".xlsx": b"PK\x03\x04", ".eml": None, ".csv": None, ".txt": None}
MAX_BYTES = 25 * 1024 * 1024


class UnsafeFile(Exception):
    pass


def validate_file(path: Path, allowed_root: Path | None = None) -> str:
    """Return the file kind or raise UnsafeFile."""
    p = Path(path)
    if p.is_symlink():
        raise UnsafeFile(f"symlink not allowed: {p.name}")
    if allowed_root is not None:
        root = Path(allowed_root).resolve()
        if root not in p.resolve().parents and p.resolve() != root:
            raise UnsafeFile(f"path escapes allowed root: {p.name}")
    ext = p.suffix.lower()
    if ext not in MAGIC:
        raise UnsafeFile(f"file type not allowed: {ext}")
    size = p.stat().st_size
    if size == 0 or size > MAX_BYTES:
        raise UnsafeFile(f"file size not allowed: {size}")
    magic = MAGIC[ext]
    if magic:
        with open(p, "rb") as f:
            if not f.read(len(magic)) == magic:
                raise UnsafeFile(f"content does not match extension: {p.name}")
    else:
        with open(p, "rb") as f:
            head = f.read(4096)
        if b"\x00" in head:
            raise UnsafeFile(f"binary content in text file: {p.name}")
    return ext.lstrip(".")


# ---------- page classification ----------
TITLES = [
    ("ID_CARD", ["IDENTITY CARD", "KAD PENGENALAN", "MYKAD", "PASSPORT"]),
    ("K1", ["CUSTOMS DECLARATION FORM K1"]),
    ("K2", ["CUSTOMS DECLARATION FORM K2"]),
    ("BL", ["BILL OF LADING", "NON-NEGOTIABLE COPY"]),
    ("INV", ["COMMERCIAL INVOICE"]),
    ("PL", ["PACKING LIST"]),
    ("DO", ["DELIVERY ORDER", "D/O NO"]),
    ("PERMIT", ["PERMIT APPLICATION", "PERMIT / APPLICATION NO", "PERMIT"]),
    ("NOTICE", ["D/O RELEASE HOLD NOTICE", "HOLD NOTICE", "NOTICE", "NOTIS"]),
]
CUES = {
    "BL": [r"\bB/?L NO\b", r"SAID TO CONTAIN", r"PORT OF LOADING", r"FREIGHT TERMS", r"NOTIFY PARTY"],
    "INV": [r"INVOICE NO", r"INCOTERM", r"Unit USD", r"Amount USD", r"Bank A/C"],
    "PL": [r"Net kg", r"Gross kg", r"INVOICE REF", r"\bCartons\b"],
    "K1": [r"K1/\d{2}/PKL", r"IMPORTER", r"DECLARANT"],
    "K2": [r"K2/\d{2}/PKL", r"EXPORTER"],
    "DO": [r"D/?O NO", r"DELIVER TO", r"Haulier", r"Driver"],
    "PERMIT": [r"PRM\d{6}", r"APPLICANT", r"Status:\s*(APPROVED|PENDING)"],
    "NOTICE": [r"on hold\.\s*Reason", r"Issued by officer", r"HOLD NOTICE"],
    "ID_CARD": [r"\b\d{6}-\d{2}-\d{4}\b.*\n.*\b(BIN|BINTI|A/L|A/P)\b", r"\bPHOTO\b", r"WARGANEGARA"],
}


def classify_page(text: str) -> tuple[str, float]:
    """Return (doc_type, score 0..1). Titles are matched fuzzily to survive OCR noise."""
    up = (text or "").upper()
    head = "\n".join(up.splitlines()[:6])
    best, best_s = "UNKNOWN", 0.0
    for dtype, titles in TITLES:
        for t in titles:
            if t in up:
                s = 1.0 if t in head else 0.8
            else:
                s = max((fuzz.partial_ratio(t, line) for line in head.splitlines() if line.strip()),
                        default=0) / 100.0
                s = s if s >= 0.85 else 0.0
            if dtype == "PERMIT" and t == "PERMIT" and s and "PERMIT" not in head:
                s *= 0.5
            if s > best_s:
                best, best_s = dtype, s
    # Cue words break ties and rescue pages whose title is unreadable
    cue_scores = {d: sum(bool(re.search(c, text or "", re.I)) for c in cs) / len(cs) for d, cs in CUES.items()}
    cue_best = max(cue_scores, key=cue_scores.get)
    if best_s < 0.85 and cue_scores[cue_best] >= 0.4:
        return cue_best, round(0.5 + cue_scores[cue_best] / 2, 2)
    if best == "UNKNOWN" and cue_scores[cue_best] > 0:
        return cue_best, round(cue_scores[cue_best] / 2, 2)
    return best, round(best_s, 2)
