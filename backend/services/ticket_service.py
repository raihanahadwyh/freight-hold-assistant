"""Telegram intake, agent processing and the ticket state machine."""
from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.agents.graph import GRAPH_VERSION, run_agent
from backend.core.logging import get_logger, masked_run_log
from backend.ingestion.normalizer import find_bls, find_containers, find_jobs, normalize_container
from backend.models import ReplyDraft, TelegramLink, Ticket, TicketMessage, User
from backend.privacy.gateway import get_gateway
from backend.privacy.vault import get_vault
from backend.services import queue

log = get_logger("tickets")

TRANSITIONS = {
    "NEW": {"PENDING_REVIEW", "MANUAL_REPLY_NEEDED"},
    "PENDING_REVIEW": {"APPROVED", "REJECTED", "MANUAL_REPLY_NEEDED", "PENDING_REVIEW"},
    "REJECTED": {"PENDING_REVIEW", "MANUAL_REPLY_NEEDED", "CLOSED"},
    "MANUAL_REPLY_NEEDED": {"APPROVED", "PENDING_REVIEW", "CLOSED"},
    "APPROVED": {"SENT", "APPROVED", "MANUAL_REPLY_NEEDED"},
    "SENT": {"CLOSED"},
    "CLOSED": set(),
}


class StateConflict(Exception):
    pass


def transition(t: Ticket, new: str) -> None:
    if new not in TRANSITIONS.get(t.status, set()):
        raise StateConflict(f"cannot move ticket {t.ref} from {t.status} to {new}")
    t.status = new
    t.updated_at = datetime.now(timezone.utc)
    # pending_since drives the 2-hour reminder; it restarts whenever a new draft waits
    t.pending_since = datetime.now(timezone.utc) if new == "PENDING_REVIEW" else None


def chat_hash(chat_id) -> str:
    return get_vault().keyed_hash(f"chat|{chat_id}")


def extract_identifiers(text: str) -> list[str]:
    ids = find_jobs(text) + find_bls(text) + find_containers(text)
    # loose container formats such as "FQVU 522259-5" are covered by find_containers;
    # also accept lower-case job numbers
    for m in re.finditer(r"\b(im|ex)\s?26\d{4}\b", text, re.I):
        j = m.group(0).replace(" ", "").upper()
        if j not in ids:
            ids.append(j)
    return ids


def _next_ref(db: Session) -> str:
    n = db.execute(select(func.count(Ticket.id))).scalar() or 0
    return f"TCK-{n + 1:06d}"


def intake_update(db: Session, update: dict) -> tuple[Ticket | None, bool]:
    """Create a ticket for a Telegram update. Returns (ticket, created). Idempotent on update_id."""
    uid = update.get("update_id")
    msg = update.get("message") or update.get("edited_message") or {}
    chat = (msg.get("chat") or {}).get("id")
    text_ = msg.get("text")
    if not isinstance(uid, int) or chat is None or not isinstance(text_, str):
        raise ValueError("unsupported update structure")
    existing = db.execute(select(Ticket).where(Ticket.telegram_update_id == uid)).scalar_one_or_none()
    if existing:
        return existing, False
    text_ = text_[:2000]
    link = db.execute(select(TelegramLink).where(TelegramLink.chat_id_hash == chat_hash(chat),
                                                 TelegramLink.is_active)).scalar_one_or_none()
    vault = get_vault()
    chat_token = link.chat_token if link else vault.token_for("CHATID", str(chat))
    masked = get_gateway().mask(text_).text
    ids = extract_identifiers(text_)       # job/B-L/container numbers are business ids, not personal data
    t = Ticket(ref=_next_ref(db), telegram_update_id=uid, chat_token=chat_token,
               telegram_link_id=link.id if link else None, customer_id=link.customer_id if link else None,
               is_linked_sender=bool(link), status="NEW", identifiers=ids)
    db.add(t)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        existing = db.execute(select(Ticket).where(Ticket.telegram_update_id == uid)).scalar_one_or_none()
        return existing, False
    db.add(TicketMessage(ticket_id=t.id, direction="in", masked_text=masked))
    queue.enqueue(db, "process_ticket", f"ticket:{t.id}", {"ticket_id": t.id})
    db.commit()
    vault.flush()
    masked_run_log({"event": "ticket_created", "ticket": t.ref, "linked": bool(link), "ids": len(ids)})
    return t, True


def _least_loaded_ops(db: Session) -> int | None:
    ops = db.execute(select(User).where(User.role == "operations", User.is_active)).scalars().all()
    if not ops:
        return None
    load = {u.id: 0 for u in ops}
    for uid, n in db.execute(select(Ticket.assigned_to, func.count()).where(
            Ticket.status.in_(["PENDING_REVIEW", "MANUAL_REPLY_NEEDED"])).group_by(Ticket.assigned_to)).all():
        if uid in load:
            load[uid] = n
    return min(load, key=lambda k: (load[k], k))


def process_ticket(db: Session, ticket_id: int) -> Ticket:
    t = db.get(Ticket, ticket_id, populate_existing=True)
    if t is None or t.status not in ("NEW", "REJECTED", "MANUAL_REPLY_NEEDED", "PENDING_REVIEW"):
        return t
    msg = db.execute(select(TicketMessage).where(TicketMessage.ticket_id == t.id, TicketMessage.direction == "in")
                     .order_by(TicketMessage.id)).scalars().first()
    state = run_agent({"ticket_id": t.id, "ticket_ref": t.ref, "masked_message": msg.masked_text if msg else "",
                       "customer_id": t.customer_id, "is_linked_sender": t.is_linked_sender,
                       "identifiers": t.identifiers or [], "trace": []})
    t.intent = state.get("intent")
    t.language = state.get("language")
    t.injection_flag = bool((state.get("flags") or {}).get("injection"))
    if state.get("shipment_id"):
        t.shipment_id = state["shipment_id"]
    if t.assigned_to is None:
        t.assigned_to = _least_loaded_ops(db)
    if state.get("proposed_reply") and not state.get("requires_manual_review"):
        ver = (db.execute(select(func.max(ReplyDraft.draft_version)).where(ReplyDraft.ticket_id == t.id)).scalar() or 0) + 1
        inv = state.get("investigation") or {}
        db.add(ReplyDraft(ticket_id=t.id, draft_version=ver, draft_text=state["proposed_reply"],
                          citation_data=state.get("citations") or [], evidence_ids=state.get("evidence_ids") or [],
                          investigation={"likely_cause": inv.get("likely_cause"),
                                         "evidence_strength": inv.get("evidence_strength"),
                                         "current_state": inv.get("current_state"),
                                         "similar_cases": state.get("closed_case_results") or [],
                                         "dd_total": (state.get("dd") or {}).get("total_amount"),
                                         "trace": state.get("trace"), "graph": GRAPH_VERSION},
                          model_run_id=state.get("model_run_id"), prompt_version=state.get("prompt_version")))
        t.manual_reason = None
        transition(t, "PENDING_REVIEW")
    else:
        t.manual_reason = (state.get("handover_reason") or "needs a person")[:500]
        if t.status != "MANUAL_REPLY_NEEDED":
            transition(t, "MANUAL_REPLY_NEEDED")
    db.commit()
    masked_run_log({"event": "ticket_processed", "ticket": t.ref, "status": t.status, "intent": t.intent,
                    "trace": [x.get("node") for x in state.get("trace", [])]})
    return t


def latest_draft(db: Session, ticket_id: int) -> ReplyDraft | None:
    return db.execute(select(ReplyDraft).where(ReplyDraft.ticket_id == ticket_id)
                      .order_by(ReplyDraft.draft_version.desc())).scalars().first()


def text_hash(s: str) -> str:
    return hashlib.sha256((s or "").encode()).hexdigest()
