"""Section-aware chunking that preserves page numbers.

Procedures: one chunk per numbered section *per page* (a section that continues on the
next page becomes two chunks, each with the correct page). Each chunk keeps the list of
clause numbers it contains (e.g. ["3.1","3.2"]) so a citation to a clause can be
validated. Closed cases: one chunk per page (sections 1-3 / 4-6), prefixed with the
case header (job, direction, carrier, closed date) and a quality flag.

The procedure sections here are 20-200 tokens, so the blueprint's 600-900 token window
would merge unrelated sections; section boundaries are used instead (see docs/ai_harness.md).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import pymupdf

FOOTER_RE = re.compile(r"^(Selat Bestari Logistics \|.*|Fictional document for a training exercise.*|Page \d+ of \d+)$")
SECTION_RE = re.compile(r"^(\d+)\.\s+(\S.*)$")
CLAUSE_RE = re.compile(r"^(\d+\.\d+)\s+(.*)$")


@dataclass
class Chunk:
    chunk_id: str
    document_id: str
    document_name: str
    file_name: str
    version: str | None
    section: str | None
    section_title: str | None
    page_number: int
    text: str
    clauses: list[str] = field(default_factory=list)
    meta: dict = field(default_factory=dict)


def _clean_lines(text: str) -> list[str]:
    out = []
    for ln in text.splitlines():
        s = ln.strip()
        if not s or FOOTER_RE.match(s):
            continue
        out.append(s)
    return out


def _join_wrapped(lines: list[str], join_after_heading: bool = False) -> list[str]:
    """Re-join clause lines that the PDF wrapped onto two lines. Table cells after a
    heading stay on separate lines unless `join_after_heading` (closed cases)."""
    out: list[str] = []
    for ln in lines:
        prev = out[-1] if out else ""
        new_item = SECTION_RE.match(ln) or CLAUSE_RE.match(ln) or ln.startswith("Document ")
        prev_is_clause = bool(CLAUSE_RE.match(prev)) or prev.startswith("Document ")
        prev_is_heading = bool(SECTION_RE.match(prev)) and not CLAUSE_RE.match(prev)
        if out and not new_item and ((prev_is_clause and not prev.endswith(".")) or
                                     (join_after_heading and (prev_is_heading or prev_is_clause or True))):
            out[-1] = prev + " " + ln
        else:
            out.append(ln)
    return out


def chunk_procedure(path: Path, doc_code: str, version: str, title: str) -> list[Chunk]:
    doc = pymupdf.open(path)
    chunks: list[Chunk] = []
    cur_sec, cur_title = None, None
    for pno, page in enumerate(doc, 1):
        lines = _clean_lines(page.get_text())
        if pno == 1 and lines and lines[0] == title:
            lines = lines[1:]
        # Tables: replace the loose cell lines by one readable line per row ("a | b | c"),
        # so a table row is retrieved and cited as a unit.
        try:
            tables = [t.extract() for t in page.find_tables().tables]
        except Exception:
            tables = []
        for tb in tables:
            cells = [str(c).replace("\n", " ").strip() for row in tb for c in row if c]
            hdr = [str(c).strip() for c in tb[0]]
            rows = [f"Table row: {' | '.join(f'{h}: {str(c).strip()}' for h, c in zip(hdr, r))}" for r in tb[1:]]
            first = next((i for i, ln in enumerate(lines) if ln == cells[0]), None)
            if first is None:
                continue
            j, k = first, 0
            while j < len(lines) and k < len(cells) and lines[j] == cells[k]:
                j, k = j + 1, k + 1
            lines = lines[:first] + rows + lines[j:]
        buf: list[str] = []
        clauses: list[str] = []
        sec_on_page = cur_sec

        def flush():
            if buf:
                body = "\n".join(buf)
                cid = f"{doc_code}-v{version}-p{pno}-s{sec_on_page or 0}"
                stitle = cur_title if sec_on_page else "Document control (version, effective date, status, owner)"
                if any(c.chunk_id == cid for c in chunks):
                    cid += f"-{len(chunks)}"
                chunks.append(Chunk(cid, doc_code, title, path.name, version, sec_on_page or "0", stitle, pno,
                                    f"{title} ({doc_code} v{version}) - section {sec_on_page or 0}. {stitle}\n{body}",
                                    list(clauses)))

        tbl_rows = []
        for ln in _join_wrapped(lines):
            m = SECTION_RE.match(ln)
            if m and not CLAUSE_RE.match(ln):
                flush()
                buf, clauses = [], []
                cur_sec, cur_title = m.group(1), m.group(2)
                sec_on_page = cur_sec
                buf.append(ln)
                continue
            c = CLAUSE_RE.match(ln)
            if c:
                clauses.append(c.group(1))
            buf.append(ln)
            tbl_rows.append(ln)
        flush()
    return chunks


CASE_FIELDS = ["Job", "Direction", "Carrier", "Customer", "Closed", "Handler"]
QUALITY_MARKERS = {
    "bad_practice": [r"do not repeat", r"without approval", r"another customer's", r"data incident"],
    "incomplete": [r"Outcome not recorded", r"TBC - handler left", r"\bTBC\b"],
}


def parse_case_header(text: str) -> dict:
    lines = _clean_lines(text)
    try:
        i = lines.index("Job")
    except ValueError:
        return {}
    labels = lines[i:i + 6]
    values = lines[i + 6:]
    vals, buf = [], []
    # values may wrap; the next numbered section ends the header
    for ln in values:
        if re.match(r"^1\.\s", ln):
            break
        buf.append(ln)
    # job, direction, carrier are single tokens; date is dd/mm/yyyy; customer & handler wrap
    job = buf[0] if buf else None
    direction = buf[1] if len(buf) > 1 else None
    rest = buf[2:]
    di = next((k for k, v in enumerate(rest) if re.fullmatch(r"\d{2}/\d{2}/\d{4}", v)), None)
    carrier_customer = rest[:di] if di is not None else rest
    carrier = None
    for n in (3, 2, 1):
        cand = " ".join(carrier_customer[:n])
        if cand in ("Pelican Shipping", "Orchid Container Line", "Meridian Line", "Tanjung Marine"):
            carrier, customer = cand, " ".join(carrier_customer[n:])
            break
    else:
        customer = " ".join(carrier_customer)
    if carrier is None and carrier_customer:
        carrier = carrier_customer[0]
    closed = rest[di] if di is not None else None
    handler = " ".join(rest[di + 1:]) if di is not None else None
    return {"job": job, "direction": direction, "carrier": carrier, "customer": customer, "closed": closed,
            "handler": handler, "labels": labels}


def chunk_case(path: Path) -> tuple[list[Chunk], dict]:
    doc = pymupdf.open(path)
    case_id = path.stem
    full = "\n".join(p.get_text() for p in doc)
    hdr = parse_case_header(doc[0].get_text())
    quality = [q for q, pats in QUALITY_MARKERS.items() if any(re.search(p, full, re.I) for p in pats)]
    chunks = []
    for pno, page in enumerate(doc, 1):
        lines = _join_wrapped(_clean_lines(page.get_text()), join_after_heading=True)
        # drop the header table from page 1 (it is stored as metadata instead)
        if pno == 1:
            try:
                start = next(i for i, ln in enumerate(lines) if re.match(r"^1\.\s", ln))
                lines = lines[start:]
            except StopIteration:
                pass
        secs = [SECTION_RE.match(ln).group(1) for ln in lines if SECTION_RE.match(ln)]
        body = "\n".join(lines)
        prefix = (f"Closed case {case_id} ({hdr.get('direction', '')}, {hdr.get('carrier', '')}, closed "
                  f"{hdr.get('closed', '')}). HISTORICAL EXAMPLE, NOT A RULE.")
        chunks.append(Chunk(f"{case_id}-p{pno}", case_id, f"Closed case {case_id}", path.name, None,
                            secs[0] if secs else None, None, pno, prefix + "\n" + body, secs,
                            {"quality": quality, "direction": hdr.get("direction"), "carrier": hdr.get("carrier"),
                             "closed": hdr.get("closed"), "job": hdr.get("job")}))
    return chunks, hdr
