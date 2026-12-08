"""Record linking: job number > B/L > validated container > vessel/voyage (+customer) >
terminal/date window. Every link records its method and confidence; ambiguous or
conflicting links are flagged for manual review instead of being forced."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta

from backend.ingestion.normalizer import normalize_company


@dataclass
class Link:
    jobs: list[str]
    method: str               # job_no / bl / container / vessel_voyage_customer / vessel_voyage / terminal_window / none
    confidence: str           # high / medium / low / none
    warnings: list[str] = field(default_factory=list)


@dataclass
class LinkIndex:
    jobs: dict = field(default_factory=dict)              # job_no -> job record
    bl_to_job: dict = field(default_factory=dict)
    container_to_jobs: dict = field(default_factory=dict)
    voyage_to_jobs: dict = field(default_factory=dict)    # "PELICAN BAY 41S" -> {jobs}
    job_customer_key: dict = field(default_factory=dict)  # job -> normalised customer name
    permit_to_job: dict = field(default_factory=dict)
    invoice_to_bl: dict = field(default_factory=dict)
    job_terminal: dict = field(default_factory=dict)
    job_window: dict = field(default_factory=dict)        # job -> (discharge, gate_out)

    def add_voyage(self, voyage: str, job: str):
        if voyage and job in self.jobs:
            self.voyage_to_jobs.setdefault(voyage.upper(), set()).add(job)


def link_text(idx: LinkIndex, jobs: list[str], bls: list[str], containers: list[str],
              voyages: list[str] = (), text: str = "", when: date | None = None) -> Link:
    warnings: list[str] = []
    known_jobs = [j for j in jobs if j in idx.jobs]
    unknown_jobs = [j for j in jobs if j not in idx.jobs]
    bl_jobs = [idx.bl_to_job[b] for b in bls if b in idx.bl_to_job]
    cn_jobs = sorted({j for c in containers for j in idx.container_to_jobs.get(c, [])})

    if known_jobs:
        for j in known_jobs:
            other = [cj for cj in cn_jobs if cj not in known_jobs]
            if other:
                warnings.append(f"container belongs to {','.join(other)} but message cites {j}")
        return Link(known_jobs, "job_no", "high" if not warnings else "medium", warnings)
    if unknown_jobs:
        warnings.append(f"cited job {','.join(unknown_jobs)} not found in job list")
    if bl_jobs:
        return Link(sorted(set(bl_jobs)), "bl", "high", warnings)
    if cn_jobs:
        if len(cn_jobs) > 1 and when:
            # container re-used across jobs: pick the job whose movement window covers the date
            near = [j for j in cn_jobs if _in_window(idx, j, when)]
            if len(near) == 1:
                return Link(near, "container_date", "medium", warnings + ["container used by several jobs"])
            warnings.append("container used by several jobs; manual review")
            return Link([], "ambiguous", "none", warnings)
        return Link(cn_jobs, "container", "high" if not unknown_jobs else "medium", warnings)
    for v in voyages:
        cands = sorted(idx.voyage_to_jobs.get(v.upper(), []))
        if not cands:
            continue
        low = normalize_company(text)
        with_cust = [j for j in cands if idx.job_customer_key.get(j) and idx.job_customer_key[j] in low]
        if len(with_cust) == 1:
            return Link(with_cust, "vessel_voyage_customer", "medium", warnings)
        return Link(cands, "vessel_voyage", "low", warnings + ["voyage-level notice applies to all jobs on it"])
    return Link([], "none", "none", warnings)


def _in_window(idx: LinkIndex, job: str, when: date, pad: int = 21) -> bool:
    d0, d1 = idx.job_window.get(job, (None, None))
    if d0 is None:
        return False
    return d0 - timedelta(days=pad) <= when <= (d1 or d0) + timedelta(days=pad)


def jobs_in_terminal_window(idx: LinkIndex, terminal: str, when: date, delay_days: int = 0) -> list[str]:
    """Import jobs whose containers were in the terminal when an advisory was issued."""
    out = []
    for job, term in idx.job_terminal.items():
        if not term or terminal.lower()[:5] not in term.lower():
            continue
        if not job.startswith("IM"):
            continue
        d0, d1 = idx.job_window.get(job, (None, None))
        if d0 is None:
            continue
        end = d1 or (when + timedelta(days=delay_days + 7))
        if d0 <= when + timedelta(days=delay_days) and end >= when:
            out.append(job)
    return out


# ---------------- OCR identifier recovery ----------------
OCR_CONFUSABLE = str.maketrans({"]": "1", "[": "1", "}": "1", "{": "1", "|": "1", "l": "1", "I": "1", "i": "1",
                                "O": "0", "o": "0", "Q": "0", "D": "0", "S": "5", "s": "5", "B": "8", "Z": "2",
                                "z": "2", "G": "6", "g": "9", "T": "7"})
LOOSE_ID_RE = __import__("re").compile(r"\b([A-Z]{3,4}[A-Z\s]?\s?[0-9\]\[}{|lIOoSsBZzGgT][0-9\]\[}{|lIOoSsBZzGgT\s.]{5,13})")


def _lev1(a: str, b: str) -> bool:
    if a == b:
        return True
    if abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        return sum(x != y for x, y in zip(a, b)) <= 1
    s, t = (a, b) if len(a) < len(b) else (b, a)
    return any(s == t[:i] + t[i + 1:] for i in range(len(t)))


def recover_ids(text: str, known_bls: set[str], known_containers: set[str]) -> tuple[list[str], list[str]]:
    """Find B/L and container numbers that OCR garbled (e.g. 'PLC N266797] 3' -> PLCN26679713).
    A candidate is accepted only if it is within edit distance 1 of exactly one known id."""
    import re as _re

    bls, cns = set(), set()
    for m in LOOSE_ID_RE.finditer(text or ""):
        raw = _re.sub(r"[\s.]", "", m.group(1))
        prefix, rest = raw[:4], raw[4:].translate(OCR_CONFUSABLE)
        cand = (prefix.upper() + rest)
        if not _re.fullmatch(r"[A-Z]{4}\d{6,11}", cand):
            continue
        hits_b = [b for b in known_bls if _lev1(cand, b)]
        hits_c = [c for c in known_containers if _lev1(cand, c)]
        if len(hits_b) == 1 and not hits_c:
            bls.add(hits_b[0])
        elif len(hits_c) == 1 and not hits_b:
            cns.add(hits_c[0])
    # Common OCR slip in carrier prefixes: TJIMR / TIMR -> TJMR
    for m in _re.finditer(r"\b(?:TJIMR|TIMR|TJMB|PLCH|0RCH|ORCK|MRON)\s?(\d{8})\b", text or ""):
        for b in known_bls:
            if b.endswith(m.group(1)):
                bls.add(b)
    return sorted(bls), sorted(cns)


def link_by_profile(profiles: dict, party_key: str | None, description: str | None, qty: int | None) -> list[str]:
    """Level-4 linking: customer + goods description + quantity from the job's shipment advice.
    Returns the unique matching job or []."""
    if not description:
        return []
    from rapidfuzz import fuzz

    d = description.lower()
    keys = party_key if isinstance(party_key, (set, list, tuple)) else ({party_key} if party_key else set())
    if not keys and qty is None:
        return []   # description alone is never enough
    cands = []
    for job, p in profiles.items():
        if keys and p.get("party_key") not in keys:
            continue
        if fuzz.token_set_ratio(d, (p.get("goods") or "").lower()) < 80:
            continue
        if qty is not None and p.get("units") is not None and qty != p["units"]:
            continue
        cands.append(job)
    return cands if len(cands) == 1 else []
