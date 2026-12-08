"""Deterministic rules that turn text (e-mails, tracker remarks) into typed events.

Rules are ordered; the first matching rule wins for a given text. Each rule states the
event type, the cause it signals (if any), the signal class and how strong the source is.
Signal classes:
  cause      - states a reason for a hold/delay
  resolution - states that a hold ended (release, D/O issued, approval)
  info       - dated fact useful for the timeline (ETA, job opened, D&D invoice)
  vague      - chasing / "pending" / "status?" with no reason (never used as a cause)
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

from backend.ingestion.normalizer import parse_date


@dataclass(frozen=True)
class Rule:
    pattern: str
    event_type: str
    cause: str | None
    signal: str
    direction: str = "both"     # restrict to import/export jobs if needed


EMAIL_RULES: list[Rule] = [
    # ---- resolutions / facts first (so "release obtained" is not read as a hold) ----
    Rule(r"Customs release obtained and D/O issued", "released_do_issued", None, "resolution", "import"),
    Rule(r"Please find D&D invoice", "dd_invoice", None, "info"),
    Rule(r"K2 approved|export declaration approved", "k2_approved", None, "resolution", "export"),
    # ---- import causes ----
    Rule(r"Tariff classification .* is doubtful|queried the HS classification|Customs query HS code",
         "customs_hs_query", "customs_hs_query", "cause", "import"),
    Rule(r"valuation (unit|query)|declared CIF value is lower|raised a valuation query", "customs_valuation_query",
         "customs_valuation_query", "cause", "import"),
    Rule(r"selected for physical examination|Customs examination", "customs_examination", "customs_examination",
         "cause", "import"),
    Rule(r"Import permit.*has not been approved|approval for .* has not been approved|clearance for .* has not been "
         r"approved|Permit not approved yet|SIRIM-MCMC approval .* not been approved",
         "permit_pending", "permit_pending", "cause", "import"),
    Rule(r"agency counter\. Application still processing", "permit_pending_followup", "permit_pending", "cause",
         "import"),
    Rule(r"Import duty and SST payable|Duty payment required|release only after payment is credited",
         "duty_unpaid", "duty_unpaid", "cause", "import"),
    Rule(r"D/O for B/L .* cannot be released|freight .* unpaid|Freight unpaid|D/O hold|D/O pending, outstanding "
         r"charges at origin|Telex release", "do_not_released", "do_not_released", "cause", "import"),
    Rule(r"do not match the invoice / packing list|Discrepancy B/L vs invoice|waiting for the shipper to amend the B/L|"
         r"amended B/L", "document_mismatch", "document_mismatch", "cause", "import"),
    Rule(r"is delayed due to|Vessel delay notice", "vessel_delay", "vessel_delay", "cause"),
    Rule(r"Yard congestion advisory|high yard utilisation", "port_congestion", "port_congestion", "cause", "import"),
    Rule(r"warehouse is full|Gudang penuh|hold the container, we will inform", "consignee_not_ready",
         "consignee_not_ready", "cause", "import"),
    Rule(r"no trailer available|no trailer|driver shortage", "haulier_shortage", "haulier_shortage", "cause"),
    # ---- export causes ----
    Rule(r"K2 export declaration queried|K2 query", "k2_query", "k2_query", "cause", "export"),
    Rule(r"VGM \(verified gross mass\)|VGM missing|have not received the VGM", "vgm_missing", "vgm_missing", "cause",
         "export"),
    Rule(r"(licence|certificate|approval) is still pending approval|Export permit pending", "export_permit_pending",
         "export_permit_pending", "cause", "export"),
    Rule(r"due to space constraint .* rolled|rolled to the next sailing|Roll notice", "rolled_cargo", "rolled_cargo",
         "cause", "export"),
    Rule(r"no empty .* available|Empty release", "empty_shortage", "empty_shortage", "cause", "export"),
    Rule(r"documents received after the cut-off|We still do not have the final invoice", "missed_cutoff_docs",
         "missed_cutoff", "cause", "export"),
    Rule(r"did not make cut-off", "carrier_missed_cutoff_notice", "missed_cutoff", "cause", "export"),
    # ---- info / vague ----
    Rule(r"Free time .* ends|note free time ends|Free time warning", "free_time_warning", None, "info"),
    Rule(r"Pre-alert|ETA Port Klang", "eta_notice", None, "info"),
    Rule(r"We have opened the job", "job_opened", None, "info"),
    Rule(r"D&D of RM .* billed by carrier|attached the carrier D&D invoice", "dd_billed_note", None, "info"),
    Rule(r"D&D charges .* please explain|kenapa tinggi", "customer_dd_query", None, "vague"),
    Rule(r"where is my container|Update please|any update|status\?|Boleh update|Any news|gate out time|"
         r"pls check this one|still waiting|Pls see attached", "customer_chase", None, "vague"),
]

TRACKER_RULES: list[Rule] = [
    Rule(r"valuation|value low|minta dokumen bayar|PO \+ TT", "customs_valuation_query", "customs_valuation_query",
         "cause", "import"),
    Rule(r"\bHS\b|k1 query \(hs\)|HS query", "customs_hs_query", "customs_hs_query", "cause", "import"),
    Rule(r"CE selected|kena exam|physical exam", "customs_examination", "customs_examination", "cause", "import"),
    Rule(r"duty|SST", "duty_unpaid", "duty_unpaid", "cause", "import"),
    Rule(r"D/O belum release|frt origin|do hold|D/O hold", "do_not_released", "do_not_released", "cause", "import"),
    Rule(r"BL vs inv mismatch|amend BL", "document_mismatch", "document_mismatch", "cause", "import"),
    Rule(r"OGA approval|waiting permit|permit not ready|permit pnd", "permit_pending", "permit_pending", "cause",
         "import"),
    Rule(r"no trailer", "haulier_shortage", "haulier_shortage", "cause"),
    Rule(r"yard full|congest", "port_congestion", "port_congestion", "cause", "import"),
    Rule(r"vessel late|new ETA", "vessel_delay", "vessel_delay", "cause"),
    Rule(r"k2 .*mismatch|k2 kena query|k2 query", "k2_query", "k2_query", "cause", "export"),
    Rule(r"VGM", "vgm_missing", "vgm_missing", "cause", "export"),
    Rule(r"lesen eksport|export permit|permit not ready|permit pnd|waiting permit", "export_permit_pending",
         "export_permit_pending", "cause", "export"),
    Rule(r"rolled", "rolled_cargo", "rolled_cargo", "cause", "export"),
    Rule(r"kontena kosong|no empty", "empty_shortage", "empty_shortage", "cause", "export"),
    Rule(r"late docs|next vsl", "missed_cutoff", "missed_cutoff", "cause", "export"),
    Rule(r"delivered|all ok|^ok$|released", "tracker_ok", None, "info"),
    Rule(r".*", "tracker_vague", None, "vague"),   # "delay - pls chase", "pending", "status?", "on hold" ...
]


def match_rule(text: str, rules: list[Rule], direction: str) -> Rule | None:
    for r in rules:
        if r.direction not in ("both", direction):
            continue
        if re.search(r.pattern, text or "", re.I | re.S):
            return r
    return None


# ---------------- date extraction from message bodies ----------------

def extract_dates(text: str, sent: date | None) -> dict:
    """Pull the dates a message states (scheduled exam, revised ETA, earliest pickup, ...)."""
    y = sent.year if sent else 2026
    out: dict = {}
    pats = {
        "revised_eta": r"Revised ETA Port Klang:\s*(\d{2}/\d{2}/\d{4})",
        "previous_eta": r"\(previously\s*(\d{2}/\d{2}/\d{4})\)",
        "exam_date": r"Examination scheduled\s*(\d{2}/\d{2}/\d{4})",
        "free_time_ends": r"Free time ends\s*(\d{2}/\d{2}/\d{4})",
        "next_sailing": r"(?:next available sailing|rolled to the next sailing|next vessel)\s*(\d{2}/\d{2}(?:/\d{4})?)",
        "earliest_pickup": r"Earliest pickup\s*(\d{2}/\d{2}(?:/\d{4})?)",
        "full_until": r"full until\s*(\d{2}/\d{2}(?:/\d{4})?)",
        "no_empty_until": r"until\s*(\d{2}/\d{2}(?:/\d{4})?)",
        "cutoff": r"cut-off is\s*(\d{2}/\d{2}/\d{4})",
        "discharge": r"Discharge date\s*(\d{2}/\d{2}/\d{4})",
        "empty_return": r"empty return\s*(\d{2}/\d{2}/\d{4})",
        "eta": r"ETA Port Klang \([^)]*\)\s*(\d{2}/\d{2}/\d{4})",
    }
    for k, p in pats.items():
        m = re.search(p, text or "", re.I)
        if m:
            d = parse_date(m.group(1), y)
            if d:
                out[k] = d
    m = re.search(r"delays of up to (\d+) days", text or "")
    if m:
        out["delay_days"] = int(m.group(1))
    m = re.search(r"Combined free time (\d+) days, (\d+) chargeable day\(s\)\. Total RM ([\d,]+\.\d{2})", text or "")
    if m:
        out["invoice_free_days"] = int(m.group(1))
        out["invoice_chargeable_days"] = int(m.group(2))
        out["invoice_total"] = m.group(3).replace(",", "")
    return out
