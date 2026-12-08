"""Personal-data detection for free text, structured fields and OCR output.

Two complementary detectors:
1. Pattern detector (regex): identity-card numbers, phones, e-mails, bank accounts,
   vehicle plates, addresses, Telegram chat ids, names after cue words
   ("Dear", "Hi", "Attn", "call", "Contact", "Driver", "Signed", ...).
2. Known-entity detector: an in-memory dictionary of names, companies, addresses,
   phones and e-mails harvested from the protected sources (party master, e-mail
   headers and signatures, tracker, Telegram contacts, document fields). It is loaded
   from the encrypted vault at start-up and never persisted in plain text.

Both detectors return spans; `masker.py` replaces spans with tokens.
"""
from __future__ import annotations

import re
import threading
from dataclasses import dataclass

# ---------- patterns ----------
NRIC_RE = re.compile(r"(?<!\d)(\d{6})\s?-\s?(\d{2})\s?-\s?(\d{4})(?!\d)")
NRIC_PLAIN_RE = re.compile(r"(?<![\d/])(\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{6})(?![\d/])")
PASSPORT_RE = re.compile(r"\b(?:passport(?:\s*no\.?)?[:\s]+)([A-Z]{1,2}\d{6,8})\b", re.I)
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
PHONE_RE = re.compile(
    r"(?<![\w/])(?:\+\s?\d{1,3}[\s\-]?)?(?:\(?0?\d{1,3}\)?[\s\-]?)?\d{3,4}[\s\-]\d{3,4}(?:[\s\-]\d{2,4})?(?![\w/])")
MY_MOBILE_RE = re.compile(r"(?<!\d)(?:\+?6?0)?1\d[\s\-]?\d{3,4}[\s\-]?\d{4}(?!\d)")
BANK_RE = re.compile(r"(?i)(bank\s*a/?c(?:count)?(?:\s*no\.?)?\s*[:#]?\s*)([\d][\d\- ]{5,}\d)")
VEHICLE_RE = re.compile(r"(?i)(vehicle[ \t]*(?:no\.?)?[ \t]*[:#]?[ \t]*)([A-Z]{1,3}[ \t]?\d{1,4}(?:[ \t]?[A-Z])?)\b")
TELEGRAM_ID_RE = re.compile(r"(?i)(chat[_\s]?id\s*[:=#]?\s*)(-?\d{6,})")
LONG_CHAT_ID_RE = re.compile(r"(?<!\d)(7\d{8}|79\d{7})(?!\d)")
ADDRESS_RE = re.compile(
    r"\b(?:[Ll]ot|LOT|No\.?|NO\.?|Unit|Block)\s*\d+[A-Z]?,?\s+(?:[A-Z][\w'\-]*\s?){1,4}(?:\d+)?"
    r"(?:,[ \t]*(?:\d{5}[ \t]+)?[A-Z][a-z][a-zA-Z\-]*(?:[ \t][A-Z][a-z][a-zA-Z\-]*){0,2}){0,3}")
POSTCODE_CITY_RE = re.compile(r"\b\d{5}\s+[A-Z][a-z]+(?:\s[A-Z][a-z]+)?,\s*Malaysi\w*")

_NAME = r"([A-Z][a-z][a-zA-Z'’\-]*(?:[ \t]+(?:bin|binti|a/l|a/p|A/L|A/P|@|van|de|[A-Z][a-z][a-zA-Z'’\-]*)){0,5})"
CUE_NAME_RES = [
    re.compile(r"(?:\b(?:Dear|Hi|Hello|Hai|Salam|Attn:?|Attention:?|Mr\.?|Mrs\.?|Ms\.?|Encik|Puan|Cik|Tuan)\s+)" + _NAME),
    re.compile(r"(?i:\b(?:pls|please|tolong)?\s*(?:call|contact|hubungi|ask for)\s+)" + _NAME),
    re.compile(r"(?:\b(?:Driver|Signed|Signature|Name|Nama|Contact|PIC|Handler|Applicant)\s*:?\s+)" + _NAME),
    re.compile(r"(?:Signed for the Carrier \([^)]*\):\s+)" + _NAME),
    re.compile(r"(?:Driver signature:\s+)" + _NAME),
]
NOT_NAMES = {
    "Shipper", "Team", "Valued", "Customers", "Customer", "Sir", "Madam", "All", "Boss", "Selat",
    "Bestari", "Logistics", "Customs", "Port", "Klang", "Northport", "Westports", "The", "Thank",
    "Thanks", "Please", "Pls", "Your", "Our", "We", "Dear", "Sdn", "Bhd", "Operations", "Supervisor",
    "Admin", "Status", "Today", "Tomorrow", "Morning", "Good", "Container", "Job", "Ref", "Booking",
    "Telecom", "Import", "Export", "Permit", "Approval", "Carrier", "Ticket", "Purchasing",
}


@dataclass(frozen=True)
class Span:
    start: int
    end: int
    kind: str       # PERSON / ORG / PHONE / EMAIL / NRIC / ADDRESS / BANK / VEHICLE / CHATID / PASSPORT
    value: str
    source: str     # pattern / dictionary


class KnownEntityIndex:
    """Thread-safe dictionary of known personal values -> kind."""

    def __init__(self):
        self._lock = threading.Lock()
        self.values: dict[str, str] = {}
        self.name_tokens: set[str] = set()
        self._regex: re.Pattern | None = None
        self._token_regex: re.Pattern | None = None

    def add(self, value: str | None, kind: str) -> None:
        if not value:
            return
        v = re.sub(r"\s+", " ", str(value)).strip().strip(",.;")
        if len(v) < 3:
            return
        with self._lock:
            # Prefer the more specific kind if the same value is seen twice
            if v.lower() not in {k.lower() for k in self.values} or kind in ("PERSON", "NRIC"):
                self.values[v] = kind
            if kind == "PERSON":
                for t in re.split(r"[\s@]+", v):
                    t2 = t.strip(",.")
                    if (len(t2) >= 3 and t2[0].isupper() and t2.lower() not in {"bin", "binti", "a/l", "a/p"}
                            and t2 not in NOT_NAMES):
                        self.name_tokens.add(t2)
            self._regex = None
            self._token_regex = None

    def _build(self):
        if self._regex is None:
            # multi-word values (and e-mails, phones, ids) match case-insensitively; a single
            # word (e.g. a first name like "Min") only matches when capitalised, so ordinary
            # words such as "min(" or "lee-way" are not taken for names
            multi = [v for v in self.values if not (self.values[v] == "PERSON" and " " not in v.strip())]
            single = [v for v in self.values if self.values[v] == "PERSON" and " " not in v.strip()]
            vals = sorted(multi, key=len, reverse=True)
            if vals:
                parts = [re.escape(v).replace(r"\ ", r"[\s\-]+") for v in vals]
                self._regex = re.compile(r"(?<![\w@])(?:" + "|".join(parts) + r")(?![\w@])", re.I)
            if single:
                self.name_tokens |= {v.strip() for v in single if v.strip()[:1].isupper()}
            toks = sorted(self.name_tokens, key=len, reverse=True)
            if toks:
                self._token_regex = re.compile(r"\b(?:" + "|".join(re.escape(t) for t in toks) + r")\b")

    def find(self, text: str) -> list[Span]:
        with self._lock:
            self._build()
            rx, trx = self._regex, self._token_regex
            lookup = {k.lower(): kv for k, kv in self.values.items()}
        out: list[Span] = []
        if rx:
            for m in rx.finditer(text):
                key = re.sub(r"[\s\-]+", " ", m.group(0)).lower()
                kind = lookup.get(key) or lookup.get(m.group(0).lower()) or "PERSON"
                out.append(Span(m.start(), m.end(), kind, m.group(0), "dictionary"))
        if trx:
            for m in trx.finditer(text):  # case-sensitive: capitalised name parts only
                out.append(Span(m.start(), m.end(), "PERSON", m.group(0), "dictionary_token"))
        return out

    def fuzzy_find(self, text: str, threshold: float = 86.0) -> list[Span]:
        """Approximate matches of multi-word known names/companies (OCR errors)."""
        from rapidfuzz import fuzz

        with self._lock:
            cands = [(v, k) for v, k in self.values.items() if k in ("PERSON", "ORG", "ADDRESS") and " " in v]
        out: list[Span] = []
        words = [(m.start(), m.end(), m.group(0)) for m in re.finditer(r"\S+", text)]
        if not words or not cands:
            return out
        by_len: dict[int, list] = {}
        for v, k in cands:
            by_len.setdefault(len(v.split()), []).append((v.lower(), k))
        for n, group in by_len.items():
            for i in range(0, len(words) - n + 1):
                window = " ".join(w[2] for w in words[i:i + n]).lower()
                if not re.search(r"[a-z]", window):
                    continue
                for v, k in group:
                    if abs(len(window) - len(v)) > 4 or window[:1] != v[:1]:
                        continue
                    if fuzz.ratio(window, v) >= threshold:
                        out.append(Span(words[i][0], words[i + n - 1][1], k, text[words[i][0]:words[i + n - 1][1]],
                                        "fuzzy"))
                        break
        return out

    def __len__(self):
        return len(self.values)


KNOWN = KnownEntityIndex()


def _pattern_spans(text: str) -> list[Span]:
    spans: list[Span] = []

    def add(m, kind, group=0):
        spans.append(Span(m.start(group), m.end(group), kind, m.group(group), "pattern"))

    for m in NRIC_RE.finditer(text):
        add(m, "NRIC")
    for m in NRIC_PLAIN_RE.finditer(text):
        v = m.group(1)
        # New-format company registration numbers (YYYY + entity type) are not identity numbers.
        if v[:2] in ("19", "20") and v[4:6] in ("01", "02", "03", "04", "06") and 1900 <= int(v[:4]) <= 2030:
            add(m, "REGNO", 1)
        else:
            add(m, "NRIC", 1)
    for m in PASSPORT_RE.finditer(text):
        add(m, "PASSPORT", 1)
    for m in EMAIL_RE.finditer(text):
        add(m, "EMAIL")
    for m in BANK_RE.finditer(text):
        add(m, "BANK", 2)
    for m in VEHICLE_RE.finditer(text):
        add(m, "VEHICLE", 2)
    for m in TELEGRAM_ID_RE.finditer(text):
        add(m, "CHATID", 2)
    for m in LONG_CHAT_ID_RE.finditer(text):
        add(m, "CHATID", 1)
    for m in MY_MOBILE_RE.finditer(text):
        add(m, "PHONE")
    for m in PHONE_RE.finditer(text):
        digits = re.sub(r"\D", "", m.group(0))
        # avoid dates / money / weights / HS codes: need 8+ digits and a separator or +
        if len(digits) >= 8 and ("+" in m.group(0) or re.search(r"\d[\s\-]\d", m.group(0))):
            if not re.fullmatch(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?", m.group(0).strip()):
                add(m, "PHONE")
    for m in ADDRESS_RE.finditer(text):
        if re.search(r"(?i)jalan|road|street|persiaran|lorong|taman|avenue|industrial|lot\s*\d", m.group(0)):
            add(m, "ADDRESS")
    for m in POSTCODE_CITY_RE.finditer(text):
        add(m, "ADDRESS")
    for rx in CUE_NAME_RES:
        for m in rx.finditer(text):
            name = m.group(1)
            first = name.split()[0]
            if first in NOT_NAMES or len(first) < 2:
                continue
            spans.append(Span(m.start(1), m.end(1), "PERSON", name, "pattern_cue"))
    return spans


# OCR-tolerant patterns: OCR turns digits into ] [ | l I O and drops/adds spaces.
_OD = r"[\d\]\[|lIOoSB]"
OCR_NRIC_RE = re.compile(rf"(?<![\w/]){_OD}{{4,6}}\s?{_OD}{{0,2}}\s?[-~–]\s?{_OD}{{2}}\s?[-~–]\s?{_OD}{{3,4}}(?![\w/])")
ID_LABEL_RE = re.compile(r"(?i)\b(?:IC|I/C|NRIC|MyKad|No\.?\s*K/P|K/P)\s*(?:No\.?)?\s*[:.]?\s*([^\n]{6,16}?)(?=\s{2,}|\s+[A-Z][a-z]+:|$|\n)")
OCR_PHONE_RE = re.compile(r"(?<![\w/])(?:\+\s?6\s?)?0?1\s?\d[\s\-~]?\d{3,4}[\s\-~]?\d{3,4}(?![\w/])")


def _ocr_spans(text: str, known: "KnownEntityIndex") -> list[Span]:
    spans: list[Span] = []
    for m in OCR_NRIC_RE.finditer(text):
        if sum(ch.isdigit() for ch in m.group(0)) >= 8:
            spans.append(Span(m.start(), m.end(), "NRIC", m.group(0), "ocr_pattern"))
    for m in ID_LABEL_RE.finditer(text):
        if sum(ch.isdigit() for ch in m.group(1)) >= 6:
            spans.append(Span(m.start(1), m.end(1), "NRIC", m.group(1), "ocr_label"))
    for m in OCR_PHONE_RE.finditer(text):
        spans.append(Span(m.start(), m.end(), "PHONE", m.group(0), "ocr_pattern"))
    spans += known.fuzzy_find(text)
    return spans


def detect(text: str, known: KnownEntityIndex | None = None, ocr: bool = False) -> list[Span]:
    """Return non-overlapping spans, longest-first. `ocr=True` adds error-tolerant matching."""
    if not text:
        return []
    known = known or KNOWN
    spans = _pattern_spans(text) + known.find(text)
    if ocr:
        spans += _ocr_spans(text, known)
    priority = {"NRIC": 0, "PASSPORT": 0, "EMAIL": 1, "BANK": 1, "CHATID": 1, "PHONE": 2, "ADDRESS": 3,
                "ORG": 4, "PERSON": 4, "VEHICLE": 5}
    spans.sort(key=lambda s: (s.start, -(s.end - s.start), priority.get(s.kind, 9)))
    chosen: list[Span] = []
    for s in spans:
        if chosen and s.start < chosen[-1].end:
            prev = chosen[-1]
            # Overlap: merge into one span covering both (never drop a detected part);
            # keep the more sensitive kind.
            kind = prev.kind if priority.get(prev.kind, 9) <= priority.get(s.kind, 9) else s.kind
            if s.end > prev.end:
                chosen[-1] = Span(prev.start, s.end, kind, text[prev.start:s.end], prev.source + "+" + s.source)
            elif kind != prev.kind:
                chosen[-1] = Span(prev.start, prev.end, kind, prev.value, prev.source)
            continue
        chosen.append(s)
    return chosen


TOKEN_RE = re.compile(r"\[(?:PERSON|ORG|PHONE|EMAIL|NRIC|ADDRESS|BANK|VEHICLE|CHATID|PASSPORT|SIGNATURE|"
                      r"ID_DOCUMENT|STAFF|CUSTOMER|CHAT)_[0-9a-f]{6,10}\]")


def redact_for_log(text: str) -> str:
    """Last-resort redaction used by the logging filter and the masked run log."""
    if not text:
        return text
    spans = [s for s in detect(text) if not TOKEN_RE.fullmatch(s.value)]
    out, last = [], 0
    for s in spans:
        out.append(text[last:s.start])
        out.append(f"[{s.kind}_REDACTED]")
        last = s.end
    out.append(text[last:])
    return "".join(out)
