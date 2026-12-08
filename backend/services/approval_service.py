"""Human approval and the transactional outbox.

approve(): verify role + ownership + state + draft version, save final text, record
reviewer/time/edits, create the outbox row - all in ONE transaction. The unique
idempotency key on the outbox and the state check make a second approval a 409.
Nothing in this module talks to Telegram; the outbox worker does, after commit.
"""
from __future__ import annotations

import difflib
import re
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.agents import guardrails
from backend.core.permissions import can_act_on_ticket
from backend.models import Approval, OutboxMessage, ReplyDraft, TelegramLink, Ticket, User
from backend.privacy.detector import TOKEN_RE
from backend.services.ticket_service import StateConflict, latest_draft, text_hash, transition


class Forbidden(Exception):
    pass


def _edit_summary(a: str, b: str) -> str:
    if a == b:
        return "no changes"
    sm = difflib.SequenceMatcher(None, a, b)
    ops = [op for op in sm.get_opcodes() if op[0] != "equal"]
    ratio = sm.ratio()
    return f"{len(ops)} change(s); similarity {ratio:.0%}; {len(b) - len(a):+d} chars"


def _check(user: User, t: Ticket):
    if user.role == "admin" or not can_act_on_ticket(user, t):
        raise Forbidden("not allowed to act on this ticket")


def _outbox(db: Session, t: Ticket, approval: Approval, text: str, key: str):
    if not t.chat_token:
        raise StateConflict("no reply channel")
    if not t.is_linked_sender and t.shipment_id is not None:
        raise StateConflict("refusing to send shipment details to an unlinked chat")
    db.add(OutboxMessage(ticket_id=t.id, approval_id=approval.id, telegram_link_id=t.telegram_link_id,
                         chat_token=t.chat_token, idempotency_key=key, text_masked=text, status="PENDING"))


def approve(db: Session, user: User, ticket_id: int, draft_id: int, final_text: str | None = None,
            note: str = "", confirm: bool = False) -> Approval:
    if not confirm:
        raise StateConflict("explicit confirmation required before sending")
    t = db.execute(select(Ticket).where(Ticket.id == ticket_id).with_for_update()).scalar_one_or_none()
    if t is None:
        raise LookupError("ticket not found")
    _check(user, t)
    if t.status != "PENDING_REVIEW":
        raise StateConflict(f"ticket is {t.status}, not PENDING_REVIEW")
    d = latest_draft(db, t.id)
    if d is None or d.id != draft_id:
        raise StateConflict("draft is not the latest version")
    final = (final_text if final_text is not None else d.draft_text).strip()
    _validate_human_text(db, t, final)
    a = Approval(ticket_id=t.id, draft_id=d.id, reviewer_id=user.id,
                 decision="approved" if final == d.draft_text.strip() else "edited", original_text=d.draft_text,
                 final_text=final, original_text_hash=text_hash(d.draft_text), final_text_hash=text_hash(final),
                 edit_summary=_edit_summary(d.draft_text, final), review_note=note[:1000])
    db.add(a)
    db.flush()
    if t.assigned_to is None:
        t.assigned_to = user.id
    _outbox(db, t, a, final, f"send:{t.id}:draft:{d.id}")
    transition(t, "APPROVED")
    db.commit()
    return a


def manual_reply(db: Session, user: User, ticket_id: int, text: str, note: str = "", confirm: bool = False) -> Approval:
    """A person writes (and thereby approves) a reply for a MANUAL_REPLY_NEEDED / REJECTED ticket."""
    if not confirm:
        raise StateConflict("explicit confirmation required before sending")
    t = db.execute(select(Ticket).where(Ticket.id == ticket_id).with_for_update()).scalar_one_or_none()
    if t is None:
        raise LookupError("ticket not found")
    _check(user, t)
    if t.status not in ("MANUAL_REPLY_NEEDED", "REJECTED"):
        raise StateConflict(f"ticket is {t.status}")
    text = text.strip()
    _validate_human_text(db, t, text)
    if t.status == "REJECTED":
        transition(t, "MANUAL_REPLY_NEEDED")
    n = db.execute(select(Approval).where(Approval.ticket_id == t.id, Approval.decision == "manual_reply")).all()
    a = Approval(ticket_id=t.id, draft_id=None, reviewer_id=user.id, decision="manual_reply", original_text="",
                 final_text=text, final_text_hash=text_hash(text), edit_summary="written by staff",
                 review_note=note[:1000])
    db.add(a)
    db.flush()
    if t.assigned_to is None:
        t.assigned_to = user.id
    _outbox(db, t, a, text, f"send:{t.id}:manual:{len(n) + 1}")
    transition(t, "APPROVED")
    db.commit()
    return a


def reject(db: Session, user: User, ticket_id: int, draft_id: int, reason: str) -> Approval:
    t = db.execute(select(Ticket).where(Ticket.id == ticket_id).with_for_update()).scalar_one_or_none()
    if t is None:
        raise LookupError("ticket not found")
    _check(user, t)
    if t.status != "PENDING_REVIEW":
        raise StateConflict(f"ticket is {t.status}, not PENDING_REVIEW")
    d = latest_draft(db, t.id)
    if d is None or d.id != draft_id:
        raise StateConflict("draft is not the latest version")
    a = Approval(ticket_id=t.id, draft_id=d.id, reviewer_id=user.id, decision="rejected",
                 original_text=d.draft_text, original_text_hash=text_hash(d.draft_text), edit_summary="rejected",
                 review_note=reason[:1000])
    db.add(a)
    transition(t, "REJECTED")
    db.commit()
    return a


def close(db: Session, user: User, ticket_id: int) -> Ticket:
    t = db.get(Ticket, ticket_id)
    if t is None:
        raise LookupError("ticket not found")
    _check(user, t)
    transition(t, "CLOSED")
    db.commit()
    return t


def reassign(db: Session, user: User, ticket_id: int, to_user_id: int) -> Ticket:
    if user.role != "supervisor":
        raise Forbidden("only a supervisor can reassign")
    t = db.get(Ticket, ticket_id)
    target = db.get(User, to_user_id)
    if t is None or target is None or target.role not in ("operations", "supervisor") or not target.is_active:
        raise LookupError("ticket or user not found")
    t.assigned_to = target.id
    t.updated_at = datetime.now(timezone.utc)
    db.commit()
    return t


def _validate_human_text(db: Session, t: Ticket, text: str):
    """Even human-approved text must not leak other people's data or other customers' jobs."""
    if not text or len(text) > 4000:
        raise StateConflict("reply text empty or too long")
    from backend.models import Container, Customer, Shipment

    own_jobs, own_bls, own_cn = set(), set(), set()
    if t.customer_id:
        for s in db.execute(select(Shipment).where(Shipment.customer_id == t.customer_id)).scalars():
            own_jobs.add(s.job_no)
            if s.bl_no:
                own_bls.add(s.bl_no)
            own_cn |= set(db.execute(select(Container.container_no).where(Container.shipment_id == s.id)).scalars())
    errs = guardrails.validate_draft(text, own_jobs=own_jobs, own_bls=own_bls, own_containers=own_cn,
                                     allowed_numbers={m for m in re.findall(r"[\d,]+(?:\.\d{2})?", text)},
                                     allowed_tokens=_allowed_tokens(db, t))
    # staff may legitimately adjust wording/numbers; only data-protection errors block the send
    blocking = [e for e in errs if e.startswith(("mentions another", "contains personal", "promise"))]
    if blocking:
        raise StateConflict("reply blocked: " + "; ".join(blocking))


def _allowed_tokens(db: Session, t: Ticket) -> set[str]:
    """Tokens that may be re-identified in a reply: only the linked contact and customer."""
    out = set()
    if t.telegram_link_id:
        link = db.get(TelegramLink, t.telegram_link_id)
        if link and link.contact_token:
            out.add(link.contact_token)
    return out
