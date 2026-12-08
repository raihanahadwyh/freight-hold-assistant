"""Demurrage & detention calculator. All arithmetic is deterministic Python (Decimal).
The LLM may explain the result but never produces a number.

Interpretation of the company terms (TAR-01 v3 2026, REF_carrier_free_time_and_tariff.csv,
POL-01 v2), validated against the carriers' D&D invoice e-mails and LEGACY_CHARGES:

* Import free time is COMBINED demurrage + detention, starting on the day of discharge.
  Elapsed days = empty-return date - discharge date (calendar days, weekends and public
  holidays count; no partial days). Chargeable = max(0, elapsed - free days).
  e.g. discharge 17/06, empty return 28/06, PLCN free 5 -> 11 - 5 = 6 chargeable days.
* Export detention starts when the empty is picked up (GATE OUT) and ends at full gate-in.
* Export port storage for rolled boxes: from gate-in to sailing, after 4 free days, flat
  RM30 (20ft) / RM60 (40ft) per day.
* Tiers apply in order, per container: first `tier_days` chargeable days at the tier-1
  rate, every day after at the "thereafter" rate; rate by container size (20/40).
* Tariff = the one valid on the start date (valid_from <= start).
* A missing start date means no calculation (reported as missing). A missing end date on
  an open job accrues up to the scenario "today" and is labelled as an estimate.
* Cause attribution follows POL-01 v2 s.2: days caused by a hold = min(chargeable days,
  hold days); amount for a cause = total x days caused / chargeable days. When several
  holds exist they are applied in date order and never exceed the chargeable days.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from backend.ingestion.clean_exports import TariffBand, parse_tariff

CENT = Decimal("0.01")


@dataclass
class ContainerInput:
    container_no: str
    size: str                       # "20" / "40"
    start: date | None              # discharge (import) / empty pick-up (export)
    end: date | None                # empty return (import) / full gate-in (export)
    storage_start: date | None = None   # export gate-in
    storage_end: date | None = None     # export sailing date


@dataclass
class DDInputs:
    direction: str
    carrier_code: str
    containers: list[ContainerInput]
    today: date


@dataclass
class ContainerResult:
    container_no: str
    size: str
    charge_type: str                 # combined_dd / detention / storage
    start: str | None
    end: str | None
    end_is_estimate: bool
    elapsed_days: int | None
    free_days: int
    chargeable_days: int
    tier_breakdown: list = field(default_factory=list)
    amount: Decimal = Decimal("0.00")
    status: str = "calculated"       # calculated / missing_dates / no_charge / estimate
    note: str = ""
    free_time_ends: str | None = None


def validate_dd_inputs(inp: DDInputs) -> list[str]:
    problems = []
    if inp.direction not in ("import", "export"):
        problems.append(f"unknown direction {inp.direction!r}")
    if not inp.carrier_code:
        problems.append("carrier unknown: cannot select tariff")
    for c in inp.containers:
        if c.size not in ("20", "40"):
            problems.append(f"{c.container_no}: unknown size {c.size!r}")
        if c.start is None:
            problems.append(f"{c.container_no}: start date missing")
        if c.start and c.end and c.end < c.start:
            problems.append(f"{c.container_no}: end date before start date")
    return problems


def load_tariff(path: Path) -> tuple[list[TariffBand], dict]:
    return parse_tariff(path)


def select_bands(bands: list[TariffBand], carrier: str, on: date) -> list[TariffBand]:
    valid = [b for b in bands if b.carrier_code == carrier and b.valid_from <= on]
    if not valid:
        return []
    latest = max(b.valid_from for b in valid)
    sel = [b for b in valid if b.valid_from == latest]
    return sorted(sel, key=lambda b: (b.tier_days is None, b.tier_days or 0))


def determine_free_time(direction: str, bands: list[TariffBand]) -> int:
    b = bands[0]
    return b.import_free_days if direction == "import" else b.export_free_days


def calculate_chargeable_days(start: date, end: date, free_days: int) -> tuple[int, int]:
    elapsed = (end - start).days
    return elapsed, max(0, elapsed - free_days)


def apply_tariff(days: int, size: str, bands: list[TariffBand]) -> tuple[Decimal, list[dict]]:
    remaining, total, rows = days, Decimal("0"), []
    for b in bands:
        if remaining <= 0:
            break
        rate = b.rate_20 if size == "20" else b.rate_40
        n = remaining if b.tier_days is None else min(remaining, b.tier_days)
        amt = (rate * n).quantize(CENT)
        rows.append({"tier": "thereafter" if b.tier_days is None else f"first {b.tier_days} days",
                     "days": n, "rate": str(rate), "amount": str(amt)})
        total += amt
        remaining -= n
    return total.quantize(CENT), rows


def calculate(inp: DDInputs, bands_all: list[TariffBand], storage: dict) -> dict:
    problems = validate_dd_inputs(inp)
    results: list[ContainerResult] = []
    tariff_ref = None
    for c in inp.containers:
        if c.start is None:
            results.append(ContainerResult(c.container_no, c.size, "combined_dd" if inp.direction == "import"
                                           else "detention", None, None, False, None, 0, 0,
                                           status="missing_dates", note="start date missing; not calculated"))
            continue
        bands = select_bands(bands_all, inp.carrier_code, c.start)
        if not bands:
            results.append(ContainerResult(c.container_no, c.size, "combined_dd", c.start.isoformat(), None, False,
                                           None, 0, 0, status="missing_dates", note="no tariff for carrier/date"))
            continue
        tariff_ref = f"TAR-01 v3 / REF tariff {inp.carrier_code} valid_from {bands[0].valid_from}"
        free = determine_free_time(inp.direction, bands)
        end, est = c.end, False
        if end is None:
            end, est = inp.today, True
        elapsed, chargeable = calculate_chargeable_days(c.start, end, free)
        amount, tiers = apply_tariff(chargeable, c.size, bands)
        status = "estimate" if est else ("calculated" if chargeable else "no_charge")
        results.append(ContainerResult(
            c.container_no, c.size, "combined_dd" if inp.direction == "import" else "detention", c.start.isoformat(),
            end.isoformat(), est, elapsed, free, chargeable, tiers, amount, status,
            "end date not yet known: accruing up to scenario today" if est else "",
            (c.start + timedelta(days=free)).isoformat()))
        # export storage for rolled boxes
        if inp.direction == "export" and c.storage_start and c.storage_end and storage:
            sfree = storage["storage_free_days"]
            s_el, s_ch = calculate_chargeable_days(c.storage_start, c.storage_end, sfree)
            rate = storage["storage_rate_20"] if c.size == "20" else storage["storage_rate_40"]
            s_amt = (rate * s_ch).quantize(CENT)
            results.append(ContainerResult(
                c.container_no, c.size, "storage", c.storage_start.isoformat(), c.storage_end.isoformat(), False,
                s_el, sfree, s_ch, [{"tier": "flat", "days": s_ch, "rate": str(rate), "amount": str(s_amt)}], s_amt,
                "calculated" if s_ch else "no_charge", "port storage for rolled export box (TAR-01 s.4)"))
    total = sum((r.amount for r in results), Decimal("0")).quantize(CENT)
    return {"direction": inp.direction, "carrier": inp.carrier_code, "as_of": inp.today.isoformat(),
            "containers": [_ser(r) for r in results], "total_amount": str(total), "currency": "MYR",
            "validation_problems": problems, "tariff_reference": tariff_ref,
            "max_chargeable_days": max((r.chargeable_days for r in results if r.charge_type != "storage"), default=0),
            "has_estimate": any(r.end_is_estimate for r in results)}


def _ser(r: ContainerResult) -> dict:
    d = asdict(r)
    d["amount"] = str(r.amount)
    return d


# ---------------- attribution (POL-01 v2 s.2) ----------------

@dataclass
class Hold:
    cause_code: str
    party: str
    start: date
    end: date
    evidence_ids: list[str]
    label: str = ""


def allocate_delay_causes(result: dict, holds: list[Hold]) -> dict:
    """Split each container's charge across documented holds; never assign a day without evidence."""
    rows, by_cause = [], {}
    for c in result["containers"]:
        ch = c["chargeable_days"]
        amount = Decimal(c["amount"])
        if ch <= 0 or c["start"] is None:
            continue
        cstart = date.fromisoformat(c["start"])
        free = c["free_days"]
        first_charge_day = cstart + timedelta(days=free)
        relevant = [h for h in holds if _applies(h, c)]
        remaining = ch
        allocated = Decimal("0")
        parts = []
        for i, h in enumerate(sorted(relevant, key=lambda h: h.start)):
            hold_days = max(0, (h.end - max(h.start, cstart)).days)
            days = min(remaining, hold_days)
            if days <= 0:
                continue
            amt = (amount * days / ch).quantize(CENT, ROUND_HALF_UP)
            parts.append({"cause": h.cause_code, "label": h.label, "party": h.party, "hold_days": hold_days,
                          "days_caused": days, "amount": amt, "evidence_ids": h.evidence_ids,
                          "hold": f"{h.start.isoformat()} to {h.end.isoformat()}"})
            remaining -= days
            allocated += amt
        if remaining > 0:
            parts.append({"cause": "unattributed", "label": "No documented cause", "party": "unknown",
                          "hold_days": None, "days_caused": remaining, "amount": (amount - allocated).quantize(CENT),
                          "evidence_ids": [], "hold": None})
        elif parts:
            # put any rounding remainder on the last cause so parts sum exactly to the total
            parts[-1]["amount"] += amount - allocated
        # day-by-day view: chargeable dates, and which documented hold covers each date
        days_table = []
        for k in range(ch):
            d = first_charge_day + timedelta(days=k)
            cover = [h.cause_code for h in relevant if h.start <= d < h.end]
            days_table.append({"day": k + 1, "date": d.isoformat(), "covered_by_hold": cover or ["none"]})
        for p in parts:
            key = (p["cause"], p["party"])
            agg = by_cause.setdefault(key, {"cause": p["cause"], "label": p["label"], "party": p["party"],
                                            "days": 0, "amount": Decimal("0"), "evidence_ids": set()})
            agg["days"] += p["days_caused"]
            agg["amount"] += p["amount"]
            agg["evidence_ids"].update(p["evidence_ids"])
            p["amount"] = str(Decimal(p["amount"]).quantize(CENT))
        rows.append({"container_no": c["container_no"], "charge_type": c["charge_type"], "chargeable_days": ch,
                     "amount": c["amount"], "allocation": parts, "days": days_table})
    summary = [{**v, "amount": str(v["amount"].quantize(CENT)), "evidence_ids": sorted(v["evidence_ids"])}
               for v in by_cause.values()]
    return {"per_container": rows, "by_cause": summary,
            "method": "POL-01 v2 s.2.2-2.3: days caused = min(chargeable, hold days); amount pro-rata"}


def _applies(h: Hold, c: dict) -> bool:
    if c["charge_type"] == "storage":
        return h.cause_code in ("rolled_cargo", "missed_cutoff", "vgm_missing", "k2_query",
                                "export_permit_pending", "empty_shortage")
    return True


def build_dd_report(result: dict, attribution: dict | None, invoice_checks: list[dict]) -> dict:
    return {**result, "attribution": attribution, "invoice_checks": invoice_checks}
