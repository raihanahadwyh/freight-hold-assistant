"""Shipment search and evidence-based investigation (deterministic).

The investigation never invents a reason: a cause is reported only when at least one
linked, dated or structured source states it. Tracker remarks such as "pending" or
"delay - pls chase" are shown but never used as a cause.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from backend.core.config import get_settings
from backend.ingestion.normalizer import (find_bls, find_containers, find_jobs, normalize_bl, normalize_container,
                                          normalize_job)
from backend.models import (Charge, Container, CustomsDeclaration, Document, DocumentMismatch, Evidence, Permit,
                            Shipment)
from backend.services import dd_calculator as ddc
from backend.services.causes import CAUSES, PARTY_LABELS, cause as get_cause

SOURCE_WEIGHT = {"export": 3.0, "email": 3.0, "document": 2.5, "tracker": 2.0}
LINK_FACTOR = {"job_no": 1.0, "bl": 1.0, "container": 1.0, "container_date": 0.8, "vessel_voyage_customer": 0.9,
               "vessel_voyage": 0.5, "terminal_window": 0.4, "filename_hint": 0.8}
PRECEDENCE = ["permit_pending", "customs_hs_query", "customs_valuation_query", "customs_examination", "duty_unpaid",
              "do_not_released", "document_mismatch", "k2_query", "export_permit_pending", "vgm_missing",
              "missed_cutoff", "rolled_cargo", "empty_shortage", "port_congestion", "haulier_shortage",
              "consignee_not_ready", "vessel_delay"]
RESOLVED_BY = {
    "customs_hs_query": {"customs_approved", "released_do_issued"},
    "customs_valuation_query": {"customs_approved", "released_do_issued"},
    "customs_examination": {"customs_approved", "released_do_issued"},
    "duty_unpaid": {"customs_approved", "released_do_issued"},
    "document_mismatch": {"customs_approved", "released_do_issued"},
    "permit_pending": {"permit_approved", "customs_approved", "released_do_issued"},
    "do_not_released": {"released_do_issued"},
    "port_congestion": {"gate_out"}, "haulier_shortage": {"gate_out"}, "consignee_not_ready": {"gate_out"},
    "vessel_delay": {"discharged"},
    "k2_query": {"customs_approved", "gate_in"}, "export_permit_pending": {"permit_approved", "customs_approved"},
    "vgm_missing": {"gate_in"}, "missed_cutoff": {"gate_in"}, "rolled_cargo": set(), "empty_shortage": {"gate_out"},
}
EVENT_LABELS = {
    "job_opened": "Job opened / shipment advice sent", "eta_notice": "Pre-alert: ETA and free time advised",
    "discharged": "Container discharged", "gate_out": "Gate out", "gate_in": "Gate in at port",
    "empty_returned": "Empty returned", "declaration_submitted": "Customs declaration submitted",
    "customs_approved": "Customs approval / release", "permit_applied": "Permit applied",
    "permit_approved": "Permit approved", "released_do_issued": "Customs release + D/O issued",
    "dd_invoice": "Carrier D&D invoice", "free_time_warning": "Free-time warning sent",
    "customer_chase": "Customer chased for update", "customer_dd_query": "Customer queried D&D charges",
}


# ---------------------------------------------------------------- search

def search(db: Session, query: str) -> list[Shipment]:
    q = (query or "").strip()
    if not q or len(q) > 64:
        return []
    jobs = find_jobs(q) or ([normalize_job(q)] if normalize_job(q) else [])
    bls = find_bls(q) or ([normalize_bl(q)] if normalize_bl(q) else [])
    cns = find_containers(q)
    c = normalize_container(q)
    if c.normalized:
        cns.append(c.normalized)
    conds = []
    if jobs:
        conds.append(Shipment.job_no.in_(jobs))
    if bls:
        conds.append(Shipment.bl_no.in_(bls))
    if cns:
        sub = select(Container.shipment_id).where(Container.container_no.in_(cns))
        conds.append(Shipment.id.in_(sub))
    if not conds:
        return []
    return list(db.execute(select(Shipment).where(or_(*conds)).order_by(Shipment.job_no)).scalars())


def identifier_type(query: str) -> str:
    if find_jobs(query):
        return "job"
    if find_bls(query):
        return "bl"
    if find_containers(query) or normalize_container(query).normalized:
        return "container"
    return "unknown"


# ---------------------------------------------------------------- evidence/timeline

def evidence_for(db: Session, shipment_id: int) -> list[Evidence]:
    return list(db.execute(select(Evidence).where(Evidence.shipment_id == shipment_id)
                           .order_by(Evidence.event_date.nulls_last(), Evidence.id)).scalars())


def ev_dict(e: Evidence) -> dict:
    return {"evidence_id": e.evidence_id, "source_type": e.source_type, "source_ref": e.source_ref,
            "document_id": e.document_id, "page_number": e.page_number, "field": e.field,
            "event_date": e.event_date.isoformat() if e.event_date else None, "event_type": e.event_type,
            "cause_code": e.cause_code, "signal": e.signal, "party": e.party, "excerpt": e.masked_excerpt,
            "verification_status": e.verification_status, "link_method": e.link_method}


def build_timeline(evs: list[Evidence]) -> list[dict]:
    seen, out = set(), []
    for e in evs:
        if not e.event_date or e.event_type.startswith("document_") and e.event_type != "document_mismatch_detected":
            continue
        if e.event_type in ("tracker_vague", "dd_billed_note"):
            continue
        key = (e.event_date, e.event_type, e.source_type)
        if key in seen:
            continue
        seen.add(key)
        c = get_cause(e.cause_code)
        label = c.label if (c and e.signal == "cause") else EVENT_LABELS.get(e.event_type, e.event_type.replace("_", " "))
        out.append({"date": e.event_date.isoformat(), "event": label, "event_type": e.event_type,
                    "source_id": e.evidence_id, "source": e.source_ref, "signal": e.signal,
                    "verification": e.verification_status})
    return sorted(out, key=lambda x: x["date"])


# ---------------------------------------------------------------- investigation

def _first(evs, types, after: date | None = None):
    ds = sorted(e.event_date for e in evs if e.event_type in types and e.event_date and
                e.verification_status != "uncertain" and (after is None or e.event_date >= after))
    return ds[0] if ds else None


def investigate(db: Session, shipment: Shipment) -> dict:
    today = get_settings().today()
    evs = evidence_for(db, shipment.id)
    conts = list(db.execute(select(Container).where(Container.shipment_id == shipment.id)).scalars())
    permits = list(db.execute(select(Permit).where(Permit.shipment_id == shipment.id)).scalars())
    decls = list(db.execute(select(CustomsDeclaration).where(CustomsDeclaration.shipment_id == shipment.id)).scalars())
    mism = list(db.execute(select(DocumentMismatch).where(DocumentMismatch.shipment_id == shipment.id,
                                                          DocumentMismatch.status.in_(["confirmed", "possible"])))
                .scalars())
    cont_start = min([c.discharge_date or c.gate_out for c in conts if (c.discharge_date or c.gate_out)], default=None)

    # ---- score causes ----
    scores: dict[str, float] = defaultdict(float)
    sources: dict[str, set] = defaultdict(set)
    ev_by_cause: dict[str, list] = defaultdict(list)
    for e in evs:
        if e.signal != "cause" or not e.cause_code:
            continue
        w = SOURCE_WEIGHT.get(e.source_type, 1.0) * LINK_FACTOR.get(e.link_method, 1.0)
        if e.event_type == "carrier_missed_cutoff_notice":
            w = 1.0   # the carrier only reports the consequence; the reason is usually elsewhere
        if e.verification_status == "uncertain" and e.source_type != "tracker":
            w *= 0.6
        if e.source_type == "email" and (e.details or {}).get("sender_org") == "customer":
            w *= 0.5
        scores[e.cause_code] += w
        sources[e.cause_code].add(e.source_type)
        ev_by_cause[e.cause_code].append(e)

    conflicts, missing = [], []
    # permit evidence contradicted by the permit table (approved before arrival, or no permit at all)
    arrival = cont_start or shipment.eta_etd
    for code in ("permit_pending", "export_permit_pending"):
        if code not in scores:
            continue
        direct_mail = [e for e in ev_by_cause[code] if e.source_type == "email" and e.verification_status == "verified"]
        apr = [p for p in permits if p.status == "APR" and p.approved]
        pnd = [p for p in permits if p.status == "PND"]
        if not permits and not direct_mail:
            conflicts.append({"cause": code, "issue": "a remark/document says a permit is pending, but no permit is on "
                              "record for this job (SE16_PRMMST)"})
            scores[code] *= 0.3
        elif apr and not pnd and arrival and all(p.approved <= arrival for p in apr) and not direct_mail:
            conflicts.append({"cause": code, "issue": f"permit {apr[0].permit_no} was approved on "
                              f"{apr[0].approved.isoformat()}, before arrival/pick-up ({arrival.isoformat()}); the "
                              "'pending' remark or application copy is out of date"})
            scores[code] *= 0.3
    for e in evs:
        if (e.verification_status == "uncertain" and e.source_type == "email" and e.signal == "cause"
                and e.link_method in ("job_no", "container", "bl")):
            conflicts.append({"cause": e.cause_code, "issue": f"{e.source_ref}: references in the message do not "
                              "agree with the job records (see link warnings)", "evidence_id": e.evidence_id})

    ranked = sorted(scores, key=lambda c: (-_open_bonus(c, evs, shipment, scores), -scores[c],
                                           PRECEDENCE.index(c) if c in PRECEDENCE else 99))
    holds = _holds(ranked, ev_by_cause, evs, conts, shipment, today, cont_start)
    primary = ranked[0] if ranked else None
    # vessel delay creates no D&D: prefer a D&D-causing cause when it is comparably supported
    if primary == "vessel_delay" and len(ranked) > 1 and scores[ranked[1]] >= 0.6 * scores[primary] and \
            any(e.source_type != "tracker" for e in ev_by_cause[ranked[1]]):
        primary = ranked[1]

    if primary is None:
        strength = "unknown"
        missing.append("No source states a reason for a hold or delay on this job.")
    else:
        st = sources[primary]
        direct = [e for e in ev_by_cause[primary] if e.source_type in ("email", "export", "document")
                  and e.verification_status == "verified" and LINK_FACTOR.get(e.link_method, 1) >= 0.8]
        if any(c["cause"] == primary for c in conflicts):
            strength = "conflicting"
        elif direct and len(st) >= 2:
            strength = "confirmed"
        elif direct:
            strength = "strongly_supported" if len(direct) >= 2 else "confirmed" if any(
                e.source_type == "export" for e in direct) else "strongly_supported"
        elif len(st) >= 2:
            strength = "strongly_supported"
        else:
            strength = "possible"
        others = [c for c in ranked[1:] if c != primary and scores[c] >= 0.8 * scores[primary]
                  and c != "vessel_delay" and not _resolved_before(c, primary, holds)]
        if others and strength in ("possible",):
            strength = "conflicting"
            conflicts.append({"cause": primary, "issue": f"equally supported alternative: {others[0]}"})

    vague = [e for e in evs if e.signal == "vague" and e.source_type == "tracker"]
    if vague and not ranked:
        missing.append("Tracker remark is not specific (e.g. 'pending', 'delay - pls chase'); it does not show a cause.")
    if shipment.direction == "import" and not any(c.discharge_date for c in conts):
        missing.append("No discharge date yet: vessel not discharged or not recorded.")
    if shipment.direction == "import" and conts and not all(c.empty_return for c in conts) and any(c.discharge_date for c in conts):
        missing.append("Empty return not recorded for all containers: D&D still accruing (estimate).")
    for d in decls:
        if d.status == "SUB":
            missing.append(f"{d.form_type} {d.form_no} is submitted but not yet approved by Customs.")
    for p in permits:
        if p.status == "PND":
            missing.append(f"Permit {p.permit_no} ({p.permit_type}) pending; no approval date.")

    c = get_cause(primary)
    state = _current_state(shipment, conts, evs)
    secondary = [{"cause": x, "label": CAUSES[x].label, "score": round(scores[x], 2),
                  "evidence_ids": [e.evidence_id for e in ev_by_cause[x]]} for x in ranked if x != primary]
    is_open = shipment.legacy_status in ("HLD", "OPN", "REL", "BKD", "QRY")
    unresolved = primary and _unresolved(primary, evs)
    return {
        "shipment_reference": shipment.job_no, "shipment_type": shipment.direction,
        "bl_no": shipment.bl_no, "current_status": shipment.legacy_status, "carrier": shipment.carrier_code,
        "terminal": shipment.terminal, "vessel": shipment.vessel,
        "eta_etd": shipment.eta_etd.isoformat() if shipment.eta_etd else None,
        "current_state": state,
        "likely_cause": primary or "unknown", "likely_cause_label": c.label if c else "Not enough evidence",
        "evidence_strength": strength,
        "cause_status": ("ongoing" if unresolved and is_open else "resolved" if primary else None),
        "summary": _summary(shipment, c, strength, unresolved and is_open),
        "responsible_party": c.party if c else "unknown",
        "responsible_party_label": _party_label(c, shipment.direction),
        "payer_note": c.payer_note if c else None,
        "procedure": c.sop if c else None,
        "secondary_causes": secondary,
        "timeline": build_timeline(evs),
        "evidence_ids": [e.evidence_id for e in ev_by_cause.get(primary, [])],
        "evidence": [ev_dict(e) for e in evs],
        "holds": [{"cause": h.cause_code, "party": h.party, "start": h.start.isoformat(), "end": h.end.isoformat(),
                   "evidence_ids": h.evidence_ids} for h in holds],
        "mismatches": [{"field": m.field, "status": m.status, "severity": m.severity, "doc_a": m.doc_a,
                        "page_a": m.page_a, "value_a": m.value_a, "doc_b": m.doc_b, "page_b": m.page_b,
                        "value_b": m.value_b, "note": m.note} for m in mism],
        "missing_information": missing, "conflicts": conflicts,
        "link_warnings": shipment.link_warnings or [],
        "recommended_next_action": _next_action(c, unresolved and is_open),
        "requires_human_review": True,
    }


def _current_state(s, conts, evs) -> dict:
    """Where the shipment physically is now, from the container list (deterministic)."""
    if s.direction == "import":
        if conts and all(c.empty_return for c in conts):
            return {"code": "completed", "text": "Delivered; all empties returned.",
                    "held_now": False}
        if conts and all(c.gate_out for c in conts):
            return {"code": "delivered", "text": "Released and delivered (gate out); empty return pending.",
                    "held_now": False}
        if any(c.discharge_date for c in conts):
            released = any(e.event_type in ("customs_approved", "released_do_issued") and
                           e.verification_status != "uncertain" for e in evs)
            return {"code": "in_port_released" if released else "in_port_held",
                    "text": "Discharged and released, awaiting collection." if released else
                    "Discharged and still in port; not yet released.", "held_now": not released}
        return {"code": "not_arrived", "text": "Not yet discharged at Port Klang.", "held_now": False}
    if conts and all(c.gate_in for c in conts):
        return {"code": "gated_in", "text": "Full containers gated in at port.", "held_now": False}
    if any(c.gate_out for c in conts):
        return {"code": "empty_picked_up", "text": "Empties picked up; not all gated in.", "held_now": False}
    return {"code": "booked", "text": "Booked; no container movement yet.", "held_now": False}


def _party_label(c, direction):
    if not c:
        return PARTY_LABELS["unknown"]
    if c.party == "consignee":
        return "Consignee (the customer)"
    if c.party == "shipper":
        return "Exporter (the customer)" if direction == "export" else "Shipper (overseas supplier)"
    return PARTY_LABELS.get(c.party, c.party)


def _summary(s, c, strength, ongoing):
    if not c:
        return "The available records do not show why this shipment was held or delayed. Not enough evidence to state a cause."
    tense = "is" if ongoing else "was"
    return f"{c.label} {tense} the most likely cause ({strength.replace('_', ' ')})."


def _next_action(c, ongoing):
    if not c:
        return "Check with the carrier/customs and record the reason; do not give the customer a cause yet."
    if not ongoing:
        return f"Hold appears resolved. For questions or disputes follow {c.sop} and POL-01 (D&D responsibility)."
    return f"Follow {c.sop} (current version): see the cited actions and escalation steps."


def _open_bonus(code, evs, s, scores):
    if s.legacy_status in ("HLD", "OPN", "BKD", "QRY") and _unresolved(code, evs):
        return 1
    return 0


def _unresolved(code, evs) -> bool:
    first = min([e.event_date for e in evs if e.cause_code == code and e.signal == "cause" and e.event_date] or
                [date.min])
    res = RESOLVED_BY.get(code, set())
    return not any(e.event_type in res and e.event_date and e.event_date >= first and
                   e.verification_status != "uncertain" for e in evs)


def _resolved_before(other, primary, holds):
    ho = [h for h in holds if h.cause_code == other]
    hp = [h for h in holds if h.cause_code == primary]
    return bool(ho and hp and ho[0].end <= hp[0].start)


def _holds(ranked, ev_by_cause, evs, conts, s, today, cont_start) -> list[ddc.Hold]:
    holds = []
    gate_out = max([c.gate_out for c in conts if c.gate_out], default=None)
    for code in ranked:
        c = CAUSES[code]
        dated = sorted([e for e in ev_by_cause[code] if e.event_date], key=lambda e: e.event_date)
        if code in ("permit_pending", "export_permit_pending") and not dated:
            pend = [e for e in ev_by_cause[code] if e.event_type == "permit_pending_table"]
            if pend:
                apl = _first(evs, {"permit_applied"})
                start = max(filter(None, [apl, cont_start])) if (apl or cont_start) else None
                if start:
                    holds.append(ddc.Hold(code, c.party, start, today, [e.evidence_id for e in pend], c.label))
            continue
        if not dated or not c.creates_dd:
            continue
        start = dated[0].event_date
        if s.direction == "import" and cont_start and start < cont_start and code not in ("vessel_delay",):
            start = cont_start
        details = {}
        for e in dated:
            details.update(e.details or {})
        end = None
        if code == "port_congestion":
            dd = details.get("delay_days")
            end = min(filter(None, [gate_out, start + timedelta(days=dd) if dd else None]), default=None)
        elif code == "haulier_shortage" and details.get("earliest_pickup"):
            end = date.fromisoformat(details["earliest_pickup"])
        elif code == "consignee_not_ready" and details.get("full_until"):
            end = date.fromisoformat(details["full_until"])
        elif code == "empty_shortage" and details.get("no_empty_until"):
            end = date.fromisoformat(details["no_empty_until"])
        elif code in ("rolled_cargo", "missed_cutoff") and details.get("next_sailing"):
            end = date.fromisoformat(details["next_sailing"])
        if end is None:
            end = _first(evs, RESOLVED_BY.get(code, set()), after=start)
        if end is None:
            end = today if s.legacy_status not in ("CLS",) else (gate_out or today)
        if end > start:
            holds.append(ddc.Hold(code, c.party, start, end, [e.evidence_id for e in dated], c.label))
    return holds


# ---------------------------------------------------------------- D&D for a shipment

_TARIFF_CACHE = {}


def _tariff():
    if "t" not in _TARIFF_CACHE:
        p = get_settings().exports_dir / "REF_carrier_free_time_and_tariff.csv"
        _TARIFF_CACHE["t"] = ddc.load_tariff(p)
    return _TARIFF_CACHE["t"]


def dd_for_shipment(db: Session, s: Shipment, investigation: dict | None = None) -> dict:
    today = get_settings().today()
    conts = list(db.execute(select(Container).where(Container.shipment_id == s.id).order_by(Container.id)).scalars())
    evs = evidence_for(db, s.id)
    sailing = None
    for e in evs:
        if e.event_type in ("rolled_cargo", "carrier_missed_cutoff_notice", "missed_cutoff_docs") and (e.details or {}).get("next_sailing"):
            sailing = date.fromisoformat(e.details["next_sailing"])
    if s.direction == "export" and sailing is None:
        sto = [c for c in db.execute(select(Charge).where(Charge.shipment_id == s.id, Charge.code == "STO")).scalars()]
        if sto and sto[0].posted:
            sailing = sto[0].posted
    items = []
    for c in conts:
        if s.direction == "import":
            items.append(ddc.ContainerInput(c.container_no, c.size or "", c.discharge_date, c.empty_return))
        else:
            items.append(ddc.ContainerInput(c.container_no, c.size or "", c.gate_out, c.gate_in,
                                            storage_start=c.gate_in if sailing else None, storage_end=sailing))
    bands, storage = _tariff()
    res = ddc.calculate(ddc.DDInputs(s.direction, s.carrier_code or "", items, today), bands, storage)
    inv = investigation or investigate(db, s)
    holds = [ddc.Hold(h["cause"], h["party"], date.fromisoformat(h["start"]), date.fromisoformat(h["end"]),
                      h["evidence_ids"], CAUSES[h["cause"]].label) for h in inv["holds"]]
    attribution = ddc.allocate_delay_causes(res, holds)
    checks = []
    for e in evs:
        d = e.details or {}
        if e.event_type == "dd_invoice" and "invoice_chargeable_days" in d:
            checks.append({"source": e.source_ref, "evidence_id": e.evidence_id,
                           "carrier_chargeable_days": d["invoice_chargeable_days"],
                           "carrier_total": d["invoice_total"], "our_max_chargeable_days": res["max_chargeable_days"],
                           "our_total_combined_dd": str(sum(Decimal(x["amount"]) for x in res["containers"]
                                                            if x["charge_type"] == "combined_dd")),
                           "agrees": Decimal(d["invoice_total"]) == sum(Decimal(x["amount"]) for x in res["containers"]
                                                                       if x["charge_type"] == "combined_dd")})
    billed = defaultdict(Decimal)
    for ch in db.execute(select(Charge).where(Charge.shipment_id == s.id, Charge.code.in_(["DEM", "DET", "STO", "CRD"]))).scalars():
        billed[ch.code] += ch.amount
    if billed:
        ours = defaultdict(Decimal)
        for x in res["containers"]:
            ours["STO" if x["charge_type"] == "storage" else ("DEM" if s.direction == "import" else "DET")] += Decimal(x["amount"])
        for code in ("DEM", "DET", "STO"):
            if billed.get(code) or ours.get(code):
                checks.append({"source": "LEGACY_CHARGES", "code": code, "billed": str(billed.get(code, Decimal(0))),
                               "calculated": str(ours.get(code, Decimal(0))),
                               "agrees": billed.get(code, Decimal(0)) == ours.get(code, Decimal(0))})
        if billed.get("CRD"):
            checks.append({"source": "LEGACY_CHARGES", "code": "CRD", "credit_note": str(billed["CRD"]),
                           "note": "waiver credit note already issued"})
    return ddc.build_dd_report(res, attribution, checks)


def get_shipment(db: Session, shipment_id: int) -> Shipment | None:
    return db.get(Shipment, shipment_id)


def documents_for(db: Session, shipment_id: int) -> list[Document]:
    return list(db.execute(select(Document).where(Document.shipment_id == shipment_id).order_by(Document.doc_type)).scalars())
