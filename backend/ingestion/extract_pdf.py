"""Text extraction (text layer or OCR) and field extraction for shipment documents.

Field extractors work on two layouts:
* text-layer PDFs: one label per line, value on the next line;
* OCR text: several labels on one line and their values on the next line, with noise.
Every extracted field records how it was read (`text` / `ocr`) so mismatch detection
can downgrade OCR-based differences to "possible" instead of "confirmed".
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import pymupdf

from backend.ingestion import bundle_splitter
from backend.ingestion.normalizer import (BL_RE, find_containers, normalize_bl, parse_date, parse_number,
                                          weight_to_kg)
from backend.ingestion.ocr import file_sha256, ocr_pdf


@dataclass
class PageText:
    page_no: int
    text: str
    ocr_used: bool
    confidence: float | None = None
    rotation: int = 0
    notes: list = field(default_factory=list)


@dataclass
class ExtractedDoc:
    source_file: str
    sha256: str
    doc_type: str
    pages: list[int]
    is_scanned: bool
    fields: dict
    text: str                 # raw text (protected; mask before storing)
    page_texts: list[PageText]
    low_confidence: bool = False
    classify_score: float = 0.0


def extract_pages(path: Path) -> tuple[list[PageText], str]:
    sha = file_sha256(path)
    doc = pymupdf.open(path)
    layer = [p.get_text() for p in doc]
    if all(len(t.strip()) >= 20 for t in layer):
        return [PageText(i + 1, t, False) for i, t in enumerate(layer)], sha
    ocr = ocr_pdf(path)
    out = []
    for i, t in enumerate(layer):
        if len(t.strip()) >= 20:
            out.append(PageText(i + 1, t, False))
        else:
            o = ocr[i]
            out.append(PageText(i + 1, o.text, True, o.confidence, o.rotation, o.notes))
    return out, sha


# ---------------- helpers ----------------
COMPANY_RE = re.compile(
    r"([A-Z][A-Za-z0-9&'.\-]*(?:\s+[A-Za-z0-9&'.\-]+){0,5}?\s+"
    r"(?:Sdn\.?\s*Bhd|Co\.?,?\s*L[tl1i]d|Pte\.?\s*L[tl1i]d|Gmb[Hh]|Pvt\.?\s*L[tl1i]d|Pty\.?\s*L[tl1i]d|PT|AB|Inc\.?|Enterprise|L[tl1i]d))\b")


def _lines(text: str) -> list[str]:
    return [ln.strip() for ln in (text or "").splitlines() if ln.strip()]


def value_after(text: str, label: str, n: int = 1) -> str | None:
    """Value on the line(s) after a label line (text-layer layout)."""
    lines = _lines(text)
    for i, ln in enumerate(lines):
        if ln.upper().rstrip(".:") == label.upper().rstrip(".:"):
            vals = lines[i + 1:i + 1 + n]
            return " ".join(vals) if vals else None
    return None


def companies_in(line: str) -> list[str]:
    return [m.group(1).strip() for m in COMPANY_RE.finditer(line or "")]


def party_field(text: str, label: str, other_labels: tuple[str, ...] = ()) -> str | None:
    """Company name for `label` in either layout."""
    v = value_after(text, label)
    if v and not any(v.upper().startswith(o) for o in other_labels):
        comps = companies_in(v)
        return comps[0] if comps else v
    # OCR layout: "SHIPPER CONSIGNEE" on one line, values on the next
    lines = _lines(text)
    for i, ln in enumerate(lines):
        up = ln.upper()
        if label in up and i + 1 < len(lines):
            labels_on_line = [lb for lb in (label,) + other_labels if lb in up]
            labels_on_line.sort(key=lambda lb: up.index(lb))
            comps = companies_in(lines[i + 1])
            idx = labels_on_line.index(label)
            if idx < len(comps):
                return comps[idx]
    return None


def first_match(pattern: str, text: str, flags=re.I, group: int = 1) -> str | None:
    m = re.search(pattern, text or "", flags)
    return m.group(group).strip() if m else None


def _num(s):
    return parse_number(s) if s else None


# ---------------- per-type extractors ----------------

def extract_bl(t: str) -> dict:
    vv = re.search(r"((?:PELICAN|ORCHID|MERIDIAN|TANJUNG)\s+[A-Z]+)\s+V\.?\s?(\d{2}[NSEW])", t.upper())
    pk = re.search(r"(\d[\d,]*)\s+(CARTONS|PACKAGES|PALLETS|CTNS|PKGS)", t, re.I)
    gw = re.search(r"([\d,]+\.\d+|[\d,]{3,})\s*(KGS|KG|MT|TONNES?|LBS)\b", t, re.I)
    return {
        "bl_no": normalize_bl(first_match(r"\b((?:MRDN|ORCH|PLCN|TJMR)26\d{6})\b", t)),
        "vessel": vv.group(1) if vv else None, "voyage": vv.group(2) if vv else None,
        "issue_date": parse_date(first_match(r"(\d{2}/\d{2}/\d{4})", t)),
        "shipper": party_field(t, "SHIPPER", ("CONSIGNEE",)),
        "consignee": party_field(t, "CONSIGNEE", ("SHIPPER",)),
        "containers": find_containers(t),
        "packages": int(_num(pk.group(1))) if pk else None,
        "package_unit": pk.group(2).upper() if pk else None,
        "gross_kg": weight_to_kg(gw.group(1), gw.group(2)) if gw else None,
        "description": first_match(r"Description of goods:\s*([^\n]+)", t),
        "freight_terms": first_match(r"\b(PREPAID|COLLECT)\b", t),
    }


def _item_rows(t: str, header_last: str, n_numbers: int) -> list[tuple[str, list[str]]]:
    """Line items between the table header and TOTAL, in either layout:
    OCR: 'desc  qty  unit  amount' on one line; text layer: one cell per line."""
    ls = _lines(t)
    try:
        start = next(i for i, ln in enumerate(ls) if header_last.lower() in ln.lower()) + 1
    except StopIteration:
        return []
    rows, buf = [], []
    num = r"[\d][\d,]*\.?\d*"
    one_line = re.compile(rf"^(.*?[A-Za-z].*?)\s+((?:{num}\s+){{{n_numbers - 1}}}{num})$")
    for ln in ls[start:]:
        if ln.upper().startswith("TOTAL"):
            break
        m = one_line.match(ln)
        if m and not buf:
            rows.append((m.group(1).strip(), m.group(2).split()))
            continue
        buf.append(ln)
        if len(buf) == n_numbers + 1:
            if all(re.fullmatch(num, x) for x in buf[1:]):
                rows.append((buf[0], buf[1:]))
            buf = []
    return rows


def _clean_desc(d: str) -> str:
    return re.sub(r"\s*-\s*(?:t|ty|typ|type)(?:\s+[A-Z])?\s*$", "", d).strip()


def extract_invoice(t: str) -> dict:
    lines = [{"description": d, "qty": int(_num(nums[0]))} for d, nums in _item_rows(t, "Amount USD", 3)
             if _num(nums[0]) is not None]
    total = re.search(r"TOTAL\s*\(([A-Z]{3})\)\s*:\s*([A-Z]{3})\s*([\d,]+\.\d{2})", t)
    return {
        "invoice_no": first_match(r"\b([SE]I-26-\d{4})\b", t),
        "date": parse_date(first_match(r"(\d{2}/\d{2}/\d{4})", t)),
        "incoterm": first_match(r"\b(EXW|FOB|CFR|CIF|DAP|DDP|FCA)\b", t, 0),
        "seller": party_field(t, "SELLER", ("BUYER",)),
        "buyer": party_field(t, "BUYER", ("SELLER",)),
        "lines": lines,
        "total_qty": sum(x["qty"] for x in lines) if lines else None,
        "currency": total.group(2) if total else None,
        "total_amount": _num(total.group(3)) if total else None,
        "description": _clean_desc(lines[0]["description"]) if lines else None,
        "bl_no": normalize_bl(first_match(r"\b((?:MRDN|ORCH|PLCN|TJMR)26\d{6})\b", t)),
    }


def extract_packing_list(t: str) -> dict:
    tot = re.search(r"TOTAL:?\s*([\d,]+)\s*cartons\s+Net\s*([\d,]+\.?\d*)\s*(kg|kgs|t|mt)\s+Gross\s*([\d,]+\.?\d*)\s*"
                    r"(kg|kgs|t|mt)", t, re.I)
    rows = _item_rows(t, "Gross kg", 3)
    desc = _clean_desc(rows[0][0]) if rows else None
    return {
        "invoice_ref": first_match(r"\b([SE]I-26-\d{4})\b", t),
        "date": parse_date(first_match(r"(\d{2}/\d{2}/\d{4})", t)),
        "bl_no": normalize_bl(first_match(r"\b((?:MRDN|ORCH|PLCN|TJMR)26\d{6})\b", t)),
        "consignee": party_field(t, "CONSIGNEE", ("CONTAINER(S)", "CONTAINERS")),
        "containers": find_containers(t),
        "packages": int(_num(tot.group(1))) if tot else None,
        "net_kg": weight_to_kg(tot.group(2), tot.group(3)) if tot else None,
        "gross_kg": weight_to_kg(tot.group(4), tot.group(5)) if tot else None,
        "description": desc,
    }


def extract_declaration(t: str, form: str) -> dict:
    party_label = "IMPORTER" if form == "K1" else "EXPORTER"
    vb = re.search(r"((?:PELICAN|ORCHID|MERIDIAN|TANJUNG)\s+[A-Z]+)\s+V\.?\s?(\d{2}[NSEW])\s*/\s*([A-Z]{4}\d{8})",
                   t.upper())
    qty = value_after(t, "QUANTITY") or first_match(r"QUANTITY[^\n]*\n[^\n]*?([\d,]{3,})\s*$", t, re.M | re.I)
    hs = value_after(t, "HS CODE") or first_match(r"\b(\d{8})\b", t)
    status = first_match(r"STATUS:\s*([A-Z /]+)", t)
    return {
        "declaration_no": first_match(rf"({form}/\d{{2}}/PKL/\d{{7}})", t, 0),
        "station": first_match(r"(Port Klang\s*-\s*[A-Za-z ()]+)", t),
        "submitted": parse_date(value_after(t, "SUBMITTED") or first_match(r"(\d{2}/\d{2}/\d{4})", t)),
        "party": party_field(t, party_label, ("DECLARANT",)),
        "vessel": vb.group(1) if vb else None, "voyage": vb.group(2) if vb else None,
        "bl_no": vb.group(3) if vb else normalize_bl(first_match(r"\b((?:MRDN|ORCH|PLCN|TJMR)26\d{6})\b", t)),
        "containers": find_containers(t),
        "hs_code": re.sub(r"\D", "", hs)[:8] if hs else None,
        "description": value_after(t, "DESCRIPTION"),
        "quantity": int(_num(qty)) if qty and _num(qty) is not None else None,
        "cif_myr": _num(value_after(t, "VALUE (CIF MYR)")),
        "duty_myr": _num(value_after(t, "DUTY / TAX MYR")),
        "status": status.strip() if status else None,
    }


def extract_permit(t: str) -> dict:
    ls = _lines(t)
    ptype = None
    for i, ln in enumerate(ls[:4]):
        if ln.upper().startswith("PERMIT") and i + 1 < len(ls):
            nxt = ls[i + 1]
            if not nxt.upper().startswith("PERMIT /"):
                ptype = nxt
            break
    return {
        "permit_type": ptype,
        "permit_no": first_match(r"\b(PRM\d{6})\b", t),
        "applicant": party_field(t, "APPLICANT", ("PERMIT / APPLICATION NO.",)),
        "hs_code": first_match(r"HS\s*(\d{8})", t),
        "status": first_match(r"Status:\s*([A-Z]+)", t),
        "is_application": bool(_lines(t)) and "APPLICATION" in _lines(t)[0].upper(),
    }


def extract_do(t: str) -> dict:
    return {
        "do_no": first_match(r"\b(DO\d{4,7})\b", t),
        "bl_no": normalize_bl(first_match(r"\b((?:MRDN|ORCH|PLCN|TJMR)\s?26\s?\d{4}\s?\d{2})\b", t)),
        "date": parse_date(first_match(r"(\d{2}/\d{2}/\d{4})", t)),
        "deliver_to": party_field(t, "DELIVER TO", ("CONTAINERS",)),
        "containers": find_containers(t),
        "haulier": first_match(r"Haulier:\s*([^\n]+)", t),
        "has_driver_identity": bool(re.search(r"\bIC\b|Driver", t)),
    }


EXTRACTORS = {
    "BL": extract_bl, "INV": extract_invoice, "PL": extract_packing_list,
    "K1": lambda t: extract_declaration(t, "K1"), "K2": lambda t: extract_declaration(t, "K2"),
    "PERMIT": extract_permit, "DO": extract_do,
}


def extract_documents(path: Path) -> list[ExtractedDoc]:
    pages, sha = extract_pages(path)
    logical = bundle_splitter.split([p.text for p in pages])
    out = []
    for ld in logical:
        sel = [p for p in pages if p.page_no in ld.pages]
        text = "\n".join(p.text for p in sel)
        fields = EXTRACTORS.get(ld.doc_type, lambda t: {})(text) if ld.doc_type != "ID_CARD" else {}
        scanned = any(p.ocr_used for p in sel)
        low = any("low_confidence" in (p.notes or []) for p in sel)
        fields["_read_by"] = "ocr" if scanned else "text"
        if scanned:
            fields["_ocr_confidence"] = min(p.confidence or 0 for p in sel)
        # Linking hints that do not depend on type
        fields.setdefault("bl_no", None)
        if not fields.get("bl_no"):
            m = BL_RE.search(re.sub(r"(?<=[A-Z]{4})\s(?=26)", "", text))
            fields["bl_no"] = m.group(1).upper() if m else None
        fields["job_refs"] = sorted(set(re.findall(r"\b((?:IM|EX)26\d{4})\b", text)))
        out.append(ExtractedDoc(path.name, sha, ld.doc_type, ld.pages, scanned, fields, text, sel, low,
                                ld.score))
    return out
