"""Procedure version register: decide which procedure files are authoritative.

A file is used as a *current procedure* only if:
  * PROCEDURE_REGISTER.csv lists it with status Current,
  * it is the only Current version of that document code,
  * the PDF's own header agrees with the register (code, version, status),
  * the file exists and its hash was recorded.
Anything ambiguous is flagged `needs_review` and excluded instead of being assumed current.
"""
from __future__ import annotations

import csv
import hashlib
import io
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import pymupdf

from backend.ingestion.normalizer import parse_date

HEADER_RE = re.compile(r"Document\s+(\S+),\s*version\s+(\d+)\.\s*Effective\s+(\d{2}/\d{2}/\d{4})\.\s*Status:\s*(\w+)",
                       re.I)


@dataclass
class ProcRecord:
    doc_code: str
    version: str
    title: str
    effective: date | None
    status: str
    file: str
    is_current: bool
    superseded_date: date | None
    sha256: str | None
    needs_review: bool
    review_note: str


def read_register(proc_dir: Path) -> list[ProcRecord]:
    text = (proc_dir / "PROCEDURE_REGISTER.csv").read_text(encoding="utf-8")
    rows = list(csv.DictReader(io.StringIO(text)))
    by_code = defaultdict(list)
    for r in rows:
        by_code[r["doc_code"]].append(r)
    out = []
    for code, rs in by_code.items():
        rs.sort(key=lambda r: int(r["version"]))
        currents = [r for r in rs if r["status"].strip().lower() == "current"]
        for i, r in enumerate(rs):
            notes = []
            path = proc_dir / r["file"]
            sha = None
            if not path.exists():
                notes.append("file missing")
            else:
                sha = hashlib.sha256(path.read_bytes()).hexdigest()
                first = pymupdf.open(path)[0].get_text()
                m = HEADER_RE.search(first.replace("\n", " "))
                if not m:
                    notes.append("no version header in document")
                else:
                    if m.group(1) != code or m.group(2) != r["version"] or m.group(4).lower() != r["status"].lower():
                        notes.append(f"document header ({m.group(1)} v{m.group(2)} {m.group(4)}) disagrees with register")
            is_cur = r["status"].strip().lower() == "current"
            if is_cur and len(currents) != 1:
                notes.append("more than one current version registered")
            nxt = rs[i + 1] if i + 1 < len(rs) else None
            out.append(ProcRecord(code, r["version"], r["title"], parse_date(r["effective_date"]), r["status"],
                                  r["file"], is_cur and not notes, parse_date(nxt["effective_date"]) if nxt else None,
                                  sha, bool(notes), "; ".join(notes)))
    return out
