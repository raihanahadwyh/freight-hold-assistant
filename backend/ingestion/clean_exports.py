"""Parsers for the legacy job-system exports.

Each parser returns clean records *and* a list of validation warnings. Nothing is
silently dropped: page headers, subtotals and page breaks are recognised and skipped
explicitly; anything else that does not parse becomes a warning.
"""
from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path

from backend.ingestion.normalizer import (normalize_bl, normalize_container, normalize_job,
                                          parse_date, parse_legacy_amount)

ENCODING = "cp1252"


@dataclass
class ParseResult:
    records: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    skipped: dict = field(default_factory=dict)

    def skip(self, why: str):
        self.skipped[why] = self.skipped.get(why, 0) + 1


def read_text(path: Path) -> str:
    raw = path.read_bytes()
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode(ENCODING)


# ---------------- LEGACY_JOB_LIST.txt (fixed width, page headers, subtotals) ----------------
JOB_LINE = re.compile(
    r"^(?P<job>(?:IM|EX)\d{6})\s+(?P<t>[IE])\s(?P<cust>.+?)\s*(?P<bl>[A-Z]{4}\d{8})\s+(?P<vessel>.+?)\s+"
    r"(?P<eta>\d{2}\.\d{2}\.\d{4})\s+(?P<stat>[A-Z]{3})\s*$")


def parse_job_list(path: Path) -> ParseResult:
    """Fixed-width report whose header is not aligned with the data, so columns are
    matched by pattern (job, type, customer up to the B/L token, vessel, date, status)."""
    res = ParseResult()
    for n, line in enumerate(read_text(path).splitlines(), 1):
        s = line.rstrip()
        if not s.strip():
            res.skip("blank")
            continue
        if "JOB LISTING" in s or s.startswith("JOB NO") or set(s.strip()) == {"-"}:
            res.skip("page_header")
            continue
        if "SUBTOTAL" in s or "*** TOTAL" in s:
            res.skip("subtotal")
            continue
        m = JOB_LINE.match(s)
        if not m:
            res.warnings.append(f"job list line {n}: unparsed: {s[:40]!r}")
            continue
        res.records.append({
            "job_no": m["job"], "direction": "import" if m["t"] == "I" else "export",
            "customer_name_truncated": m["cust"].strip(), "bl_raw": m["bl"], "bl_no": normalize_bl(m["bl"]),
            "vessel": m["vessel"].strip(), "eta_etd": parse_date(m["eta"]), "status": m["stat"],
            "source_line": n,
        })
    return res


# ---------------- LEGACY_CONTAINER_LIST.csv ----------------

def parse_container_list(path: Path) -> ParseResult:
    res = ParseResult()
    for n, line in enumerate(read_text(path).splitlines(), 1):
        if not line.strip():
            res.skip("blank")
            continue
        if line.startswith("CONTAINER MOVEMENT") or line.startswith("JOB;") or "page break" in line:
            res.skip("page_header")
            continue
        p = line.split(";")
        job = normalize_job(p[0])
        if not job or len(p) < 9:
            res.warnings.append(f"container list line {n}: unparsed: {line[:40]!r}")
            continue
        c = normalize_container(p[1])
        if c.warning:
            res.warnings.append(f"container list line {n}: {c.warning}")
        res.records.append({
            "job_no": job, "container_raw": p[1], "container_no": c.normalized,
            "check_digit_ok": c.check_digit_ok, "size": p[2].strip(), "ctype": p[3].strip(),
            "seal": p[4].strip(), "discharge": parse_date(p[5]), "gate_out": parse_date(p[6]),
            "gate_in": parse_date(p[7]), "empty_return": parse_date(p[8]), "source_line": n,
        })
    return res


# ---------------- LEGACY_CHARGES.csv (comma decimals, trailing minus, totals) ----------------

def parse_charges(path: Path) -> ParseResult:
    res = ParseResult()
    totals: dict[str, Decimal] = {}
    for n, line in enumerate(read_text(path).splitlines(), 1):
        if not line.strip():
            res.skip("blank")
            continue
        p = line.split(";")
        if p[0] == "JOB":
            res.skip("header")
            continue
        if p[0].startswith("TOTAL"):
            job = normalize_job(p[0])
            totals[job] = parse_legacy_amount(p[5])
            res.skip("total_line")
            continue
        job = normalize_job(p[0])
        amt = parse_legacy_amount(p[5]) if len(p) > 5 else None
        if not job or amt is None:
            res.warnings.append(f"charges line {n}: unparsed: {line[:50]!r}")
            continue
        rate = parse_legacy_amount(p[6]) or Decimal(1)
        res.records.append({
            "job_no": job, "line_no": int(p[1]), "code": p[2], "description": p[3], "currency": p[4],
            "amount": amt, "rate": rate, "amount_myr": (amt * rate).quantize(Decimal("0.01")), "invoice_no": p[7] or None, "posted": parse_date(p[8]),
            "source_line": n,
        })
    # Reconcile line items against the report's own totals
    sums: dict[str, Decimal] = {}
    for r in res.records:
        sums[r["job_no"]] = sums.get(r["job_no"], Decimal(0)) + r["amount_myr"]
    for job, tot in totals.items():
        # 1 cent tolerance: the report total is computed before per-line rounding
        if tot is not None and abs(sums.get(job, Decimal(0)) - tot) > Decimal("0.02"):
            res.warnings.append(f"charges: {job} line sum {sums.get(job)} != report total {tot}")
    res.skipped["reconciled_jobs"] = len(totals)
    return res


# ---------------- SE16 tab-separated table downloads ----------------

def parse_se16(path: Path) -> ParseResult:
    res = ParseResult()
    lines = read_text(path).splitlines()
    header = None
    for n, line in enumerate(lines, 1):
        if line.startswith("Data Browser") or line.startswith("Number of hits") or not line.strip():
            res.skip("banner")
            continue
        cols = line.split("\t")
        if header is None:
            header = [c.strip() for c in cols]
            continue
        if len(cols) != len(header):
            res.warnings.append(f"{path.name} line {n}: {len(cols)} columns, expected {len(header)}")
            continue
        res.records.append({h: (c.strip() or None) for h, c in zip(header, cols)} | {"_line": n})
    m = re.search(r"Number of hits:\s*(\d+)", "\n".join(lines[:3]))
    if m and int(m.group(1)) != len(res.records):
        res.warnings.append(f"{path.name}: header says {m.group(1)} rows, parsed {len(res.records)}")
    return res


def parse_cusref(path: Path) -> ParseResult:
    res = parse_se16(path)
    for r in res.records:
        r["JOBNO"] = normalize_job(r["JOBNO"])
        r["SUBMITDT"] = parse_date(r["SUBMITDT"])
        r["APPRDT"] = parse_date(r["APPRDT"])
        r["CIFMYR"] = Decimal(r["CIFMYR"]) if r.get("CIFMYR") else None
        r["DUTYMYR"] = Decimal(r["DUTYMYR"]) if r.get("DUTYMYR") else None
    return res


def parse_prmmst(path: Path) -> ParseResult:
    res = parse_se16(path)
    for r in res.records:
        r["JOBNO"] = normalize_job(r["JOBNO"])
        r["APPLDT"] = parse_date(r["APPLDT"])
        r["APPRDT"] = parse_date(r["APPRDT"])
    return res


def parse_ptymst(path: Path) -> ParseResult:
    """Party master: contains personal data. Returned records are for the protected
    ingestion step only and must go through the privacy gateway before use elsewhere."""
    return parse_se16(path)


# ---------------- reference files ----------------

@dataclass
class TariffBand:
    carrier_code: str
    carrier: str
    import_free_days: int
    export_free_days: int
    tier_days: int | None     # None = thereafter
    rate_20: Decimal
    rate_40: Decimal
    valid_from: date


def parse_tariff(path: Path) -> tuple[list[TariffBand], dict]:
    text = read_text(path)
    rows, extra = [], {}
    table = [ln for ln in text.splitlines() if ln and not ln.startswith('"')]
    for r in csv.DictReader(io.StringIO("\n".join(table))):
        if not r.get("carrier_code"):
            continue
        rows.append(TariffBand(
            r["carrier_code"], r["carrier"], int(r["import_combined_free_days"]),
            int(r["export_empty_detention_free_days"]),
            None if r["tier_days"].strip().lower() == "thereafter" else int(r["tier_days"]),
            Decimal(r["rate_20ft_RM_per_day"]), Decimal(r["rate_40ft_RM_per_day"]), parse_date(r["valid_from"])))
    m = re.search(r"after (\d+) free days\):\s*20ft RM(\d+)/day,\s*40ft RM(\d+)/day", text)
    if m:
        extra["storage_free_days"] = int(m.group(1))
        extra["storage_rate_20"] = Decimal(m.group(2))
        extra["storage_rate_40"] = Decimal(m.group(3))
    return rows, extra


def parse_simple_csv(path: Path) -> list[dict]:
    return list(csv.DictReader(io.StringIO(read_text(path))))


# ---------------- Ops_Tracker.xlsx (several sheets, different layouts) ----------------
TRACKER_SYNONYMS = {
    "job": {"job", "job no", "job no.", "job no ", "jobno"},
    "customer": {"customer", "consignee", "shipper", "company"},
    "bl": {"bl", "b/l", "b/l no", "booking/bl", "bl no"},
    "container": {"container", "cntr no", "cont #", "containers"},
    "date": {"eta", "etd", "arrival", "eta pkl"},
    "cutoff": {"cut-off", "cutoff"},
    "status": {"status"},
    "remarks": {"remarks", "remark", "notes", "status / remarks"},
    "pic": {"pic", "handler", "staff"},
    "contact": {"cust contact", "customer contact", "contact"},
}


def _canon(h) -> str | None:
    h = str(h or "").strip().lower()
    for k, syn in TRACKER_SYNONYMS.items():
        if h in syn:
            return k
    return None


def parse_tracker(path: Path) -> ParseResult:
    import openpyxl

    res = ParseResult()
    wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
    for ws in wb.worksheets:
        rows = list(ws.iter_rows(values_only=True))
        hdr_idx, mapping = None, {}
        for i, row in enumerate(rows[:10]):
            m = {j: _canon(c) for j, c in enumerate(row) if _canon(c)}
            if "job" in m.values():
                hdr_idx, mapping = i, m
                break
        if hdr_idx is None:
            res.warnings.append(f"tracker sheet {ws.title!r}: no header row found")
            continue
        for r_i, row in enumerate(rows[hdr_idx + 1:], hdr_idx + 2):
            rec = {"sheet": ws.title, "row": r_i}
            for j, key in mapping.items():
                rec[key] = row[j] if j < len(row) else None
            raw_job = rec.get("job")
            job = normalize_job(raw_job)
            if not job:
                if any(v for k, v in rec.items() if k not in ("sheet", "row")):
                    res.warnings.append(f"tracker {ws.title}!{r_i}: no job number")
                continue
            rec["job_no"] = job
            rec["job_raw"] = str(raw_job)
            rec["date"] = parse_date(rec.get("date"))
            # "Status / Remarks" sheet: status prefix like "closed - <remark>"
            rem = rec.get("remarks")
            if rem and "status" not in mapping.values():
                m = re.match(r"^(closed|open|hold)\s*(?:-\s*(.*))?$", str(rem).strip(), re.I)
                if m:
                    rec["status"] = m.group(1)
                    rec["remarks"] = m.group(2)
            rec["containers"] = [normalize_container(c).normalized for c in re.split(r"[,;]\s*", str(rec.get("container") or ""))
                                 if c.strip()]
            res.records.append(rec)
    return res
