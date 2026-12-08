"""Split a multi-page PDF into logical documents.

A new document starts when the page type changes, or when the page carries its own
document title / primary identifier (e.g. a second invoice). Pages of type UNKNOWN that
follow a known page are attached to it as continuation pages.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from backend.ingestion.file_classifier import classify_page

PRIMARY_ID = {
    "BL": r"\b(?:MRDN|ORCH|PLCN|TJMR)26\d{6}\b",
    "INV": r"\b[SE]I-26-\d{4}\b",
    "PL": r"\b[SE]I-26-\d{4}\b",
    "K1": r"K1/\d{2}/PKL/\d{7}",
    "K2": r"K2/\d{2}/PKL/\d{7}",
    "PERMIT": r"PRM\d{6}",
    "DO": r"\bDO\d{4,7}\b",
}


@dataclass
class LogicalDoc:
    doc_type: str
    pages: list[int] = field(default_factory=list)
    score: float = 0.0
    primary_id: str | None = None


def split(page_texts: list[str]) -> list[LogicalDoc]:
    docs: list[LogicalDoc] = []
    for i, text in enumerate(page_texts, 1):
        dtype, score = classify_page(text)
        pid = None
        if dtype in PRIMARY_ID:
            m = re.search(PRIMARY_ID[dtype], text or "")
            pid = m.group(0) if m else None
        cur = docs[-1] if docs else None
        continuation = (cur is not None and (dtype == "UNKNOWN" or
                        (dtype == cur.doc_type and (pid is None or pid == cur.primary_id) and score < 0.85)))
        if continuation:
            cur.pages.append(i)
            continue
        docs.append(LogicalDoc(dtype, [i], score, pid))
    return docs
