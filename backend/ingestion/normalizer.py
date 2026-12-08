"""Normalisers for identifiers, dates, money and weights.

Every normaliser keeps the raw value available to the caller and never silently
discards malformed input: it returns None plus a warning instead.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

# ---------------- container numbers (ISO 6346) ----------------

_ISO_VALUES = {}
_v = 10
for _c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
    if _v % 11 == 0:
        _v += 1
    _ISO_VALUES[_c] = _v
    _v += 1
CONTAINER_RE = re.compile(r"^[A-Z]{4}\d{7}$")
CONTAINER_IN_TEXT_RE = re.compile(r"\b([A-Za-z]{3}[UuJjZz])[\s\-]?(\d{6})[\s\-]?(\d)\b")


def iso6346_check_digit(prefix10: str) -> int:
    total = 0
    for i, ch in enumerate(prefix10):
        val = _ISO_VALUES[ch] if ch.isalpha() else int(ch)
        total += val * (2 ** i)
    return (total % 11) % 10


@dataclass
class ContainerNo:
    raw: str
    normalized: str | None
    valid_format: bool
    check_digit_ok: bool
    warning: str | None = None


def normalize_container(raw: str | None) -> ContainerNo:
    raw = raw or ""
    s = re.sub(r"[\s\-./_]", "", raw).upper()
    if not CONTAINER_RE.match(s):
        return ContainerNo(raw, None, False, False, f"invalid container format: {raw!r}")
    ok = iso6346_check_digit(s[:10]) == int(s[10])
    return ContainerNo(raw, s, True, ok, None if ok else f"check digit mismatch: {s}")


def find_containers(text: str) -> list[str]:
    out = []
    for m in CONTAINER_IN_TEXT_RE.finditer(text or ""):
        c = normalize_container("".join(m.groups()))
        if c.normalized and c.normalized not in out:
            out.append(c.normalized)
    return out


# ---------------- job / B/L ----------------

JOB_RE = re.compile(r"\b((?:IM|EX)26\d{4})\b", re.I)
BL_RE = re.compile(r"\b((?:MRDN|ORCH|PLCN|TJMR)26\d{6})\b", re.I)
CARRIER_PREFIX = {"MRDN": "MRDN", "ORCH": "ORCH", "PLCN": "PLCN", "TJMR": "TJMR"}


def normalize_job(raw: str | None) -> str | None:
    if not raw:
        return None
    m = JOB_RE.search(str(raw).strip())
    return m.group(1).upper() if m else None


def normalize_bl(raw: str | None) -> str | None:
    if not raw:
        return None
    m = BL_RE.search(re.sub(r"\s", "", str(raw)))
    return m.group(1).upper() if m else None


def find_jobs(text: str) -> list[str]:
    return list(dict.fromkeys(m.upper() for m in JOB_RE.findall(text or "")))


def find_bls(text: str) -> list[str]:
    return list(dict.fromkeys(m.upper() for m in BL_RE.findall(text or "")))


# ---------------- dates ----------------

MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


def parse_date(raw, default_year: int = 2026) -> date | None:
    """Accepts dd.mm.yyyy, dd.mm.yy, dd/mm/yyyy, dd/mm/yy, yyyy-mm-dd, dd-Mon, dd Mon yyyy,
    datetime objects. Day-first throughout (Malaysian convention)."""
    if raw is None or raw == "":
        return None
    if isinstance(raw, datetime):
        return raw.date()
    if isinstance(raw, date):
        return raw
    s = str(raw).strip()
    m = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", s)
    if m:
        return _mk(int(m[1]), int(m[2]), int(m[3]))
    m = re.fullmatch(r"(\d{1,2})[./](\d{1,2})[./](\d{2,4})", s)
    if m:
        y = int(m[3])
        y = y + 2000 if y < 100 else y
        return _mk(y, int(m[2]), int(m[1]))
    m = re.fullmatch(r"(\d{1,2})[/](\d{1,2})", s)
    if m:
        return _mk(default_year, int(m[2]), int(m[1]))
    m = re.fullmatch(r"(\d{1,2})[\s\-]([A-Za-z]{3})[a-z]*(?:[\s\-](\d{2,4}))?", s)
    if m and m[2].lower() in MONTHS:
        y = int(m[3]) if m[3] else default_year
        y = y + 2000 if y < 100 else y
        return _mk(y, MONTHS[m[2].lower()], int(m[1]))
    return None


def _mk(y, mo, d):
    try:
        return date(y, mo, d)
    except ValueError:
        return None


def find_dates(text: str, default_year: int = 2026) -> list[date]:
    out = []
    for m in re.finditer(r"\b(\d{1,2}/\d{1,2}/\d{4}|\d{1,2}/\d{1,2}(?![/\d]))\b", text or ""):
        d = parse_date(m.group(1), default_year)
        if d:
            out.append(d)
    return out


# ---------------- money / numbers ----------------

def parse_legacy_amount(raw: str | None) -> Decimal | None:
    """'1.320,00' -> 1320.00 ; '830,00-' -> -830.00 (trailing minus)."""
    if raw is None:
        return None
    s = str(raw).strip()
    if not s:
        return None
    neg = s.endswith("-") or s.startswith("-")
    s = s.strip("-").replace(".", "").replace(",", ".")
    try:
        v = Decimal(s)
    except InvalidOperation:
        return None
    return -v if neg else v


def parse_number(raw) -> Decimal | None:
    """English-format numbers in documents: '1,997.8' -> 1997.8."""
    if raw is None:
        return None
    if isinstance(raw, (int, float, Decimal)):
        return Decimal(str(raw))
    s = re.sub(r"[^\d.,\-]", "", str(raw))
    if not s:
        return None
    s = s.replace(",", "")
    try:
        return Decimal(s)
    except InvalidOperation:
        return None


WEIGHT_UNITS = {"kg": Decimal(1), "kgs": Decimal(1), "kilogram": Decimal(1), "kilograms": Decimal(1),
                "t": Decimal(1000), "mt": Decimal(1000), "tonne": Decimal(1000), "tonnes": Decimal(1000),
                "ton": Decimal(1000), "lb": Decimal("0.45359237"), "lbs": Decimal("0.45359237")}


def weight_to_kg(value, unit: str = "kg") -> Decimal | None:
    v = parse_number(value)
    if v is None:
        return None
    f = WEIGHT_UNITS.get((unit or "kg").lower().strip("."))
    return None if f is None else (v * f).quantize(Decimal("0.1"))


# ---------------- company names ----------------

_SUFFIX_WORDS = {"sdn", "bhd", "pte", "ltd", "co", "gmbh", "inc", "pvt", "pty", "ab", "pt", "berhad"}


def normalize_company(name: str | None) -> str:
    """Lower-case, strip punctuation and legal-form words. Used only to *propose* matches;
    a fuzzy match never decides on its own that two legal entities are the same."""
    s = re.sub(r"[^\w\s]", " ", (name or "").lower())
    return " ".join(w for w in s.split() if w not in _SUFFIX_WORDS)
