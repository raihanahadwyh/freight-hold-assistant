"""Cross-document comparison (B/L, invoice, packing list, K1/K2, D/O).

Rules from SOP-IMP-07 v3 section 2 (current version):
  * consignee name, weight, quantity or description differing between documents is a mismatch;
  * a weight difference within 1 percent, or a punctuation difference in a company name, is NOT.
(The superseded v2 treated *any* difference as a mismatch; we deliberately do not.)

Status values:
  confirmed      - both values read from text-layer PDFs and they really differ
  possible       - a difference, but at least one value came from OCR / fuzzy text
  ocr_uncertain  - looks like an OCR misread of the same value
  match          - equal after normalisation
Fuzzy similarity never declares two different legal names identical: a similar-but-not-
equal name from text-layer documents is still reported (as 'possible', for a person to decide).
"""
from __future__ import annotations

import re
from decimal import Decimal
from itertools import combinations

from rapidfuzz import fuzz

from backend.ingestion.normalizer import normalize_company

WEIGHT_TOLERANCE = Decimal("0.01")


def _name_key(s: str | None) -> str:
    return normalize_company(s)


def _desc_key(s: str | None) -> str:
    s = re.sub(r"\s*-\s*type\s+[A-Z]\b", "", (s or "").lower())
    return re.sub(r"[^a-z0-9 ]", " ", s).split().__str__()


def _res(field, status, severity, a, b, va, vb, note):
    return {"field": field, "status": status, "severity": severity, "doc_a": a[1], "doc_a_type": a[0],
            "page_a": a[2], "value_a": va, "doc_b": b[1], "doc_b_type": b[0], "page_b": b[2], "value_b": vb,
            "note": note}


def _ocr(*docs) -> bool:
    return any(d[3].get("_read_by") == "ocr" for d in docs)


def compare_names(field, a, b, va, vb):
    if not va or not vb:
        return None
    ka, kb = _name_key(va), _name_key(vb)
    if ka == kb:
        return _res(field, "match", "info", a, b, va, vb, "same after normalising case/punctuation/legal form")
    sim = fuzz.ratio(ka, kb)
    if _ocr(a, b) and sim >= 85:
        conf = min(d[3].get("_ocr_confidence", 100) for d in (a, b) if d[3].get("_read_by") == "ocr")
        if conf >= 85:
            # good-quality scan: a one/two-letter difference is more likely a real misspelling
            return _res(field, "possible", "medium", a, b, va, vb,
                        f"names differ by a few characters on a clear scan (OCR confidence {conf:.0f}%, "
                        f"similarity {sim:.0f}%) - check the original")
        return _res(field, "ocr_uncertain", "low", a, b, va, vb, f"likely OCR misread (similarity {sim:.0f}%, "
                    f"OCR confidence {conf:.0f}%)")
    if sim >= 85:
        return _res(field, "possible", "medium", a, b, va, vb,
                    f"similar but not identical legal names (similarity {sim:.0f}%) - confirm manually")
    return _res(field, "possible" if _ocr(a, b) else "confirmed", "high", a, b, va, vb,
                "different party name")


def compare_numbers(field, a, b, va, vb, tolerance: Decimal | None = None, unit=""):
    if va is None or vb is None:
        return None
    va, vb = Decimal(str(va)), Decimal(str(vb))
    if va == vb:
        return _res(field, "match", "info", a, b, f"{va}{unit}", f"{vb}{unit}", "equal")
    base = max(abs(va), abs(vb)) or Decimal(1)
    diff = abs(va - vb) / base
    if tolerance is not None and diff <= tolerance:
        return _res(field, "match", "info", a, b, f"{va}{unit}", f"{vb}{unit}",
                    f"within {tolerance * 100:.0f}% tolerance ({diff * 100:.2f}%)")
    sev = "high" if diff > Decimal("0.05") else "medium"   # 1-5 %: outside SOP tolerance but small
    status = "possible" if _ocr(a, b) else "confirmed"
    return _res(field, status, sev, a, b, f"{va}{unit}", f"{vb}{unit}", f"differs by {diff * 100:.1f}%")


def compare_desc(a, b, va, vb):
    if not va or not vb:
        return None
    ka = re.sub(r"[^a-z0-9 ]", " ", re.sub(r"\s*-\s*type\s+[A-Z]\b", "", va.lower())).split()
    kb = re.sub(r"[^a-z0-9 ]", " ", re.sub(r"\s*-\s*type\s+[A-Z]\b", "", vb.lower())).split()
    sim = fuzz.token_set_ratio(" ".join(ka), " ".join(kb))
    if sim >= 90:
        return _res("description", "match", "info", a, b, va, vb, f"similar ({sim:.0f}%)")
    return _res("description", "possible", "medium", a, b, va, vb,
                f"descriptions differ (similarity {sim:.0f}%) - manual validation")


def compare_documents(direction: str, docs: list[tuple[str, str, int, dict]], container_list=None) -> list[dict]:
    """docs: (doc_type, doc_id, first_page, raw_fields). Returns comparison rows
    (only non-trivial rows: matches are kept for the audit trail, too)."""
    by_type: dict[str, list] = {}
    for d in docs:
        by_type.setdefault(d[0], []).append(d)
    out = []
    party_key = {"BL": "consignee" if direction == "import" else "shipper", "INV": "buyer" if direction == "import"
                 else "seller", "PL": "consignee", "K1": "party", "K2": "party", "DO": "deliver_to"}
    decl = "K1" if direction == "import" else "K2"
    relevant = [t for t in ("BL", "INV", "PL", decl, "DO") if t in by_type]
    # names
    for ta, tb in combinations(relevant, 2):
        if direction == "export" and "PL" in (ta, tb):
            continue  # export PL lists the consignee abroad, not our exporter
        for a in by_type[ta]:
            for b in by_type[tb]:
                r = compare_names("consignee" if direction == "import" else "shipper_exporter", a, b,
                                  a[3].get(party_key[ta]), b[3].get(party_key[tb]))
                if r:
                    out.append(r)
    # weights: B/L vs packing list
    for a in by_type.get("BL", []):
        for b in by_type.get("PL", []):
            r = compare_numbers("gross_weight", a, b, a[3].get("gross_kg"), b[3].get("gross_kg"), WEIGHT_TOLERANCE,
                                " kg")
            if r:
                out.append(r)
            r = compare_numbers("packages", a, b, a[3].get("packages"), b[3].get("packages"))
            if r:
                out.append(r)
    # quantity: invoice vs declaration
    for a in by_type.get("INV", []):
        for b in by_type.get(decl, []):
            r = compare_numbers("quantity", a, b, a[3].get("total_qty"), b[3].get("quantity"))
            if r:
                out.append(r)
    # description
    for ta, tb in (("BL", "INV"), ("INV", decl), ("BL", decl)):
        for a in by_type.get(ta, []):
            for b in by_type.get(tb, []):
                r = compare_desc(a, b, a[3].get("description"), b[3].get("description"))
                if r:
                    out.append(r)
    # containers: B/L / declaration vs legacy container list
    if container_list:
        cl = set(container_list)
        for t in ("BL", decl, "DO"):
            for a in by_type.get(t, []):
                cs = set(a[3].get("containers") or [])
                if cs and cs != cl:
                    extra, missing = sorted(cs - cl), sorted(cl - cs)
                    status = "possible" if _ocr(a) else "confirmed"
                    out.append({"field": "containers", "status": status, "severity": "medium", "doc_a": a[1],
                                "doc_a_type": t, "page_a": a[2], "value_a": ",".join(sorted(cs)),
                                "doc_b": "LEGACY_CONTAINER_LIST", "doc_b_type": "EXPORT", "page_b": None,
                                "value_b": ",".join(sorted(cl)),
                                "note": f"not in container list: {extra or '-'}; missing on document: {missing or '-'}"})
    return out
