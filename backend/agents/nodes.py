"""Agent nodes. Deterministic code decides authorisation, facts and numbers; the model (if
configured) only classifies intent and words the draft from those facts. Every node
appends a short masked trace entry."""
from __future__ import annotations

import re
from datetime import date
from decimal import Decimal

from pydantic import ValidationError

from backend.agents import guardrails, tools
from backend.agents.output_schemas import IntentOut, ReplyOut
from backend.core.database import SessionLocal
from backend.integrations.llm_client import LLMUnavailable, get_llm
from backend.models import Shipment
from backend.privacy.gateway import PrivacyBlocked
from backend.services.causes import CAUSES, past_text, past_text_ms

MALAY_WORDS = {"kenapa", "tolong", "untuk", "ini", "ni", "masih", "apa", "boleh", "caj", "tahan", "sangat",
               "kontena", "bila", "sudah", "belum", "kami", "saya", "tinggi", "dah", "lagi", "mana"}
GENERIC_UNLINKED = {
    "en": "Hello. For security we can only share shipment information with a chat that our team has verified for "
          "your company. Please contact your Selat Bestari account handler, who can verify this chat. Thank you.",
    "ms": "Hai. Untuk keselamatan, kami hanya boleh berkongsi maklumat penghantaran dengan chat yang telah "
          "disahkan untuk syarikat anda. Sila hubungi pegawai akaun Selat Bestari anda untuk pengesahan. Terima kasih.",
}
GENERIC_NOT_FOUND = {
    "en": "Hello. We could not find a shipment with that reference for your account. Please check the job, B/L or "
          "container number, or contact your account handler. Thank you.",
    "ms": "Hai. Kami tidak menemui penghantaran dengan rujukan itu untuk akaun anda. Sila semak nombor job, B/L "
          "atau kontena, atau hubungi pegawai akaun anda. Terima kasih.",
}


def _t(state, node, **kw):
    state.setdefault("trace", []).append({"node": node, **kw})


def _fmt(d: str | None) -> str:
    if not d:
        return "-"
    y, m, dd = d.split("-")
    return f"{dd}/{m}/{y}"


# ---------------------------------------------------------------- input nodes

def validate_input(state):
    msg = state.get("masked_message") or ""
    if len(msg) > 2000:
        state["masked_message"] = msg[:2000]
    words = set(re.findall(r"[a-z]+", msg.lower()))
    state["language"] = "ms" if len(words & MALAY_WORDS) >= 2 else "en"
    _t(state, "validate_input", chars=len(msg), language=state["language"])
    return state


def guard_input(state):
    msg = state["masked_message"]
    flags = {"injection": bool(guardrails.detect_injection(msg)), "pii_request": guardrails.detect_pii_request(msg),
             "dispute": guardrails.detect_dispute(msg)}
    state["flags"] = flags
    _t(state, "guard_input", **flags)
    return state


def classify_intent(state):
    msg = state["masked_message"].lower()
    intent = "other"
    if re.search(r"demurrage|detention|d&d|\bcaj\b|charge|storage|invoice|bayar|tinggi|mahal|cost", msg):
        intent = "dd_charges"
    elif re.search(r"what (do|should) (we|i)|documents?|dokumen|what to do|apa (perlu|kena)|need from us|next step", msg):
        intent = "next_steps"
    elif re.search(r"why|kenapa|held|hold|tahan|stuck|delay|lambat|miss(ed)?|not shipped|so long|lama", msg):
        intent = "hold_reason"
    elif re.search(r"status|update|where|mana|any news|bila", msg):
        intent = "status"
    llm = get_llm()
    if llm.enabled:
        try:
            res = llm.complete_json("intent", "intent_classification", {"message": state["masked_message"]},
                                    max_tokens=120, ticket_ref=state.get("ticket_ref"))
            out = IntentOut.model_validate(res.data or {})
            intent = out.intent if out.intent != "other" or intent == "other" else intent
            state["flags"]["injection"] |= out.tries_to_instruct_system
            state["flags"]["pii_request"] |= out.asks_for_personal_data
            state["flags"]["dispute"] |= out.mentions_money_dispute
        except (LLMUnavailable, PrivacyBlocked, ValidationError):
            _t(state, "classify_intent", fallback="rules")
    state["intent"] = intent
    _t(state, "classify_intent", intent=intent)
    return state


def resolve_shipment(state):
    """Ownership check happens inside the tool; unlinked senders never reach shipment data."""
    if not state.get("is_linked_sender"):
        state["customer_authorized"] = False
        _t(state, "resolve_shipment", result="unlinked_sender")
        return state
    db = SessionLocal()
    try:
        ids = " ".join(state.get("identifiers") or [])
        found = tools.search_shipment(db, state.get("customer_id"), ids) if ids else []
        state["customer_authorized"] = bool(found)
        if len(found) == 1:
            state["shipment_id"], state["job_no"] = found[0].id, found[0].job_no
        elif len(found) > 1:
            state["shipment_id"] = None
            state["handover_reason"] = "message refers to several shipments"
        _t(state, "resolve_shipment", identifiers=len(state.get("identifiers") or []), owned_matches=len(found))
    finally:
        db.close()
    return state


def retrieve_evidence(state):
    db = SessionLocal()
    try:
        inv = tools.get_shipment_investigation(db, state["customer_id"], state["shipment_id"])
        state["investigation"] = inv
        state["evidence_ids"] = inv["evidence_ids"]
        state["missing_information"] = inv["missing_information"]
        state["conflicting_evidence"] = inv["conflicts"]
        if state.get("intent") in ("dd_charges",) or inv["shipment_type"]:
            state["dd"] = tools.calculate_dd(db, state["customer_id"], state["shipment_id"], inv)
        _t(state, "retrieve_evidence", cause=inv["likely_cause"], strength=inv["evidence_strength"],
           evidence=len(inv["evidence_ids"]))
    finally:
        db.close()
    return state


def retrieve_procedures(state):
    inv = state.get("investigation") or {}
    cause = CAUSES.get(inv.get("likely_cause") or "")
    results = []
    if cause and cause.sop:
        for title in ("What to tell the customer", "Documents required", "Charges and responsibility"):
            sec = tools.procedure_section(cause.sop, title)
            if sec:
                results.append(sec)
    if state.get("intent") == "dd_charges":
        for title in ("Counting days", "Who pays"):
            sec = tools.procedure_section("POL-01", title)
            if sec:
                results.append(sec)
    state["procedure_results"] = results
    _t(state, "retrieve_procedures", sections=[r["chunk_id"] for r in results])
    return state


def retrieve_cases(state):
    inv = state.get("investigation") or {}
    cause = CAUSES.get(inv.get("likely_cause") or "")
    state["closed_case_results"] = tools.search_closed_cases(cause.label, k=2) if cause else []
    _t(state, "retrieve_cases", cases=[c["case_id"] for c in state["closed_case_results"]])
    return state


def assess_evidence(state):
    inv = state.get("investigation") or {}
    strength = inv.get("evidence_strength")
    held_now = (inv.get("current_state") or {}).get("held_now")
    reason = None
    if state.get("handover_reason"):
        reason = state["handover_reason"]
    elif strength in ("confirmed", "strongly_supported"):
        pass
    elif not held_now and (inv.get("current_state") or {}).get("code") in ("completed", "delivered", "gated_in") \
            and (state.get("intent") == "status" or re.search(r"\b(still|masih|now|sekarang|currently|where)\b",
                                                                state.get("masked_message", ""), re.I)):
        pass   # verified movement records answer "is it still held / where is it?" without stating a cause
    elif strength == "conflicting":
        reason = "evidence is conflicting: " + "; ".join(c["issue"] for c in inv.get("conflicts", []))[:300]
    elif strength == "possible":
        reason = "only weak evidence for the cause (possible); a person must confirm before replying"
    else:
        reason = "not enough evidence to state a cause"
    if state.get("intent") == "dd_charges":
        dd = state.get("dd") or {}
        if dd.get("validation_problems"):
            reason = "D&D inputs incomplete: " + "; ".join(dd["validation_problems"])[:200]
    state["evidence_sufficient"] = reason is None
    if reason:
        state["requires_manual_review"] = True
        state["handover_reason"] = reason
    _t(state, "assess_evidence", sufficient=state["evidence_sufficient"])
    return state


# ---------------------------------------------------------------- drafting

def _facts(state) -> dict:
    inv, dd = state["investigation"], state.get("dd") or {}
    cause = CAUSES.get(inv["likely_cause"])
    tl = inv["timeline"]
    key_types = {"discharged", "customs_approved", "released_do_issued", "gate_out", "gate_in", "empty_returned",
                 "permit_approved", "declaration_submitted"}
    key_dates = [{"date": _fmt(t["date"]), "event": t["event"]} for t in tl
                 if t["event_type"] in key_types and t["verification"] != "uncertain"][-5:]
    cause_dates = [_fmt(t["date"]) for t in tl if t["signal"] == "cause" and t["event_type"] and
                   t.get("verification") != "uncertain"]
    docs_needed = None
    for r in state.get("procedure_results") or []:
        if "Documents required" in r["text"] and "No documents are needed" not in r["text"]:
            items = re.findall(r"^\d+\.\d+\s+(.+)$", r["text"], re.M)
            docs_needed = {"items": items, "chunk_id": r["chunk_id"]}
    party_txt = inv.get("responsible_party_label")
    strong = inv.get("evidence_strength") in ("confirmed", "strongly_supported")
    return {"job": inv["shipment_reference"], "bl": inv.get("bl_no"), "direction": inv["shipment_type"],
            "state": inv["current_state"], "cause": inv["likely_cause"],
            "cause_text": (cause.customer_text if inv.get("cause_status") == "ongoing" else
                           (past_text_ms(cause) if state.get("language") == "ms" else past_text(cause)))
            if (cause and strong) else None,
            "cause_status": inv.get("cause_status"),
            "first_cause_date": cause_dates[0] if cause_dates else None, "key_dates": key_dates,
            "responsible_party_text": party_txt, "dd": dd, "documents_needed": docs_needed,
            "language": state.get("language", "en"), "intent": state.get("intent")}


def _dd_lines(dd: dict, lang: str) -> list[str]:
    lines = []
    rows = [c for c in dd.get("containers", []) if c["chargeable_days"] > 0]
    if not dd.get("containers"):
        return lines
    if not rows:
        ends = sorted({c["free_time_ends"] for c in dd["containers"] if c.get("free_time_ends")})
        if lang == "ms":
            lines.append("Setakat ini tiada caj demurrage/detention" + (f"; masa bebas tamat {_fmt(ends[0])}." if ends else "."))
        else:
            lines.append("No demurrage/detention has accrued so far" + (f"; free time ends {_fmt(ends[0])}." if ends else "."))
        return lines
    for c in rows:
        kind = {"combined_dd": "demurrage & detention", "detention": "detention", "storage": "port storage"}[c["charge_type"]]
        est = " (estimate to date, still accruing)" if c.get("end_is_estimate") else ""
        if lang == "ms":
            lines.append(f"{c['container_no']}: {c['chargeable_days']} hari melebihi masa bebas {c['free_days']} hari, "
                         f"RM {c['amount']} ({kind}){est}.")
        else:
            lines.append(f"{c['container_no']}: {c['chargeable_days']} day(s) over the {c['free_days']}-day free time, "
                         f"RM {c['amount']} ({kind}){est}.")
    att = (dd.get("attribution") or {}).get("by_cause") or []
    if att:
        parts = []
        for a in att:
            label = CAUSES[a["cause"]].label.lower() if a["cause"] in CAUSES else "no documented cause"
            parts.append(f"{a['days']} day(s) / RM {a['amount']}: {label}")
        lines.append(("Pecahan mengikut sebab: " if lang == "ms" else "Breakdown by cause: ") + "; ".join(parts) + ".")
    lines.append(("Jumlah: RM " if lang == "ms" else "Total: RM ") + dd["total_amount"] + ".")
    return lines


def template_reply(f: dict) -> str:
    lang = f["language"]
    st = f["state"]
    out = []
    if lang == "ms":
        out.append(f"Hai, berkenaan job {f['job']}" + (f" (B/L {f['bl']})" if f.get("bl") else "") + ":")
        out.append({"completed": "Rekod kami menunjukkan penghantaran ini telah dihantar dan kontena kosong telah dipulangkan.",
                    "delivered": "Rekod kami menunjukkan kontena telah dilepaskan dan dihantar.",
                    "in_port_held": "Kontena masih di pelabuhan dan belum dilepaskan.",
                    "in_port_released": "Kontena telah dilepaskan dan menunggu untuk diambil.",
                    "not_arrived": "Kapal belum tiba / kontena belum dipunggah di Port Klang.",
                    "gated_in": "Kontena telah masuk ke pelabuhan.",
                    "empty_picked_up": "Kontena kosong telah diambil.",
                    "booked": "Tempahan telah dibuat."}.get(st["code"], ""))
    else:
        out.append(f"Hello, regarding job {f['job']}" + (f" (B/L {f['bl']})" if f.get("bl") else "") + ":")
        out.append(st["text"].replace("Delivered; all empties returned.", "Our records show the shipment was delivered "
                                      "and the empty container returned."))
    if f.get("cause_text"):
        if f.get("cause_status") == "ongoing":
            out.append(f["cause_text"] + (f" (since {f['first_cause_date']})" if f.get("first_cause_date") and lang == "en" else ""))
        else:
            out.append(f["cause_text"])
    elif f["intent"] in ("hold_reason", "status") and not st.get("held_now"):
        pass
    else:
        out.append("Kami masih mengesahkan sebabnya." if lang == "ms" else "We are still confirming the reason and "
                   "will update you; we cannot confirm a cause yet.")
    if f["key_dates"]:
        out.append(("Tarikh penting: " if lang == "ms" else "Key dates: ") +
                   "; ".join(f"{k['event']} {k['date']}" for k in f["key_dates"]) + ".")
    if f["intent"] == "dd_charges" or any(c["chargeable_days"] for c in (f["dd"] or {}).get("containers", [])):
        out += _dd_lines(f["dd"], lang)
    if f.get("documents_needed") and f.get("cause_status") == "ongoing" and f["intent"] in ("next_steps", "hold_reason", "status"):
        out.append(("Dokumen yang diperlukan daripada anda: " if lang == "ms" else "Documents we need from you: ") +
                   "; ".join(f["documents_needed"]["items"]) + ".")
    out.append("Kami akan memaklumkan sebarang perkembangan. Selat Bestari Logistics" if lang == "ms"
               else "We will update you as soon as there is progress. Selat Bestari Logistics")
    return "\n".join(x for x in out if x)


def _allowed_numbers(f: dict) -> set[str]:
    nums = set()
    for c in (f["dd"] or {}).get("containers", []):
        nums |= {str(c["chargeable_days"]), str(c["free_days"]), c["amount"], str(c.get("elapsed_days") or "")}
    for a in ((f["dd"] or {}).get("attribution") or {}).get("by_cause", []):
        nums |= {str(a["days"]), a["amount"]}
    if f["dd"]:
        nums.add(f["dd"].get("total_amount", ""))
    return {n for n in nums if n}


def generate_draft(state):
    f = _facts(state)
    from sqlalchemy import select

    from backend.models import Container

    db = SessionLocal()
    try:
        s = db.get(Shipment, state["shipment_id"])
        own = {"jobs": {s.job_no}, "bls": {s.bl_no} if s.bl_no else set(),
               "containers": set(db.execute(select(Container.container_no)
                                            .where(Container.shipment_id == s.id)).scalars())}
    finally:
        db.close()
    allowed = _allowed_numbers(f)
    draft, used_llm = None, False
    llm = get_llm()
    if llm.enabled:
        try:
            # data minimisation: the model gets the facts it needs to word the reply, not the
            # day-by-day tables or method notes
            dd = f.get("dd") or {}
            f_min = {**f, "dd": {"total_amount": dd.get("total_amount"), "containers": [
                {k: c.get(k) for k in ("container_no", "charge_type", "free_days", "chargeable_days", "amount",
                                       "end_is_estimate", "free_time_ends")} for c in dd.get("containers", [])],
                "by_cause": [{k: a.get(k) for k in ("cause", "party", "days", "amount")}
                             for a in (dd.get("attribution") or {}).get("by_cause", [])]}}
            res = llm.complete_json("customer_reply", "customer_reply", {
                "message": state["masked_message"], "facts": f_min,
                "procedures": [{"chunk_id": r["chunk_id"], "text": r["text"]} for r in state.get("procedure_results", [])],
            }, ticket_ref=state.get("ticket_ref"))
            state["model_run_id"], state["prompt_version"] = res.run_id, res.prompt_version
            out = ReplyOut.model_validate(res.data or {})
            errs = guardrails.validate_draft(out.reply, own_jobs=own["jobs"], own_bls=own["bls"],
                                             own_containers=own["containers"], allowed_numbers=allowed,
                                             allowed_tokens=set())
            if not errs and not out.needs_manual_review:
                draft, used_llm = out.reply, True
            else:
                state.setdefault("validation_errors", []).extend(errs or [f"model asked for review: {out.reason}"])
        except (LLMUnavailable, PrivacyBlocked, ValidationError) as e:
            state.setdefault("validation_errors", []).append(f"model unavailable/invalid: {type(e).__name__}")
    if draft is None:
        draft = template_reply(f)
        state["prompt_version"] = state.get("prompt_version") or "template:customer_reply@1.3"
    errs = guardrails.validate_draft(draft, own_jobs=own["jobs"], own_bls=own["bls"], own_containers=own["containers"],
                                     allowed_numbers=allowed, allowed_tokens=set())
    if errs:
        state["requires_manual_review"] = True
        state["handover_reason"] = "draft failed validation: " + "; ".join(errs)[:300]
        state["proposed_reply"] = None
    else:
        state["proposed_reply"] = draft
    cites = [r["citation"] for r in state.get("procedure_results", [])]
    state["citations"] = cites
    _t(state, "generate_draft", llm=used_llm, valid=not errs)
    return state


def generic_reply(state, kind: str):
    state["proposed_reply"] = (GENERIC_UNLINKED if kind == "unlinked" else GENERIC_NOT_FOUND)[state.get("language", "en")]
    state["citations"] = []
    sec = tools.procedure_section("POL-02", "Verify the sender")
    if sec:
        state["citations"] = [sec["citation"]]
    state["evidence_sufficient"] = True
    state["intent"] = f"{state.get('intent')}|{kind}"
    _t(state, "generic_reply", kind=kind)
    return state


def manual_handover(state, reason: str | None = None):
    state["requires_manual_review"] = True
    state["proposed_reply"] = None
    state["handover_reason"] = reason or state.get("handover_reason") or "needs a person"
    _t(state, "manual_handover", reason=state["handover_reason"][:120])
    return state
