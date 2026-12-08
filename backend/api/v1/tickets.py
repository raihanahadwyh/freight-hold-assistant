from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.core.database import get_db
from backend.core.dependencies import audit, current_user, require
from backend.core.permissions import can_view_ticket, has_perm
from backend.models import Approval, OutboxMessage, ReplyDraft, Shipment, Ticket, TicketMessage, User
from backend.schemas.api import ApproveIn, ManualReplyIn, ReassignIn, RejectIn
from backend.services import approval_service as aps
from backend.services import queue
from backend.services.ticket_service import StateConflict, latest_draft

router = APIRouter(prefix="/tickets", tags=["tickets"])


def visible_tickets(db: Session, user: User, status: str | None = None):
    q = select(Ticket).order_by(Ticket.id.desc())
    if status:
        q = q.where(Ticket.status == status)
    if has_perm(user.role, "tickets.view_all"):
        return db.execute(q).scalars().all()
    if user.role == "operations":
        return db.execute(q.where((Ticket.assigned_to == user.id) | (Ticket.assigned_to.is_(None)))).scalars().all()
    return []


def ticket_brief(db: Session, t: Ticket) -> dict:
    job = db.get(Shipment, t.shipment_id).job_no if t.shipment_id else None
    assignee = db.get(User, t.assigned_to) if t.assigned_to else None
    return {"id": t.id, "ref": t.ref, "status": t.status, "intent": t.intent, "language": t.language,
            "job_no": job, "linked_sender": t.is_linked_sender, "assigned_to": assignee.username if assignee else None,
            "manual_reason": t.manual_reason, "injection_flag": t.injection_flag,
            "pending_since": t.pending_since.isoformat() if t.pending_since else None,
            "created_at": t.created_at.isoformat() if t.created_at else None}


def _load(db: Session, user: User, ticket_id: int) -> Ticket:
    t = db.get(Ticket, ticket_id)
    # 404 (not 403) so that existence is not disclosed to users who may not see it
    if t is None or not can_view_ticket(user, t):
        if t is not None:
            audit(db, user, "ticket_view", "ticket", ticket_id, "denied")
        raise HTTPException(404, "ticket not found")
    return t


@router.get("")
def list_tickets(status: str | None = Query(None, max_length=32), user: User = Depends(current_user),
                 db: Session = Depends(get_db)):
    if not (has_perm(user.role, "tickets.view_assigned") or has_perm(user.role, "tickets.view_all")):
        raise HTTPException(403, "insufficient permission")
    return {"tickets": [ticket_brief(db, t) for t in visible_tickets(db, user, status)]}


@router.get("/{ticket_id}")
def get_ticket(ticket_id: int, user: User = Depends(require("drafts.view")), db: Session = Depends(get_db)):
    t = _load(db, user, ticket_id)
    msgs = db.execute(select(TicketMessage).where(TicketMessage.ticket_id == t.id).order_by(TicketMessage.id)).scalars()
    drafts = db.execute(select(ReplyDraft).where(ReplyDraft.ticket_id == t.id).order_by(ReplyDraft.draft_version)).scalars()
    apps = db.execute(select(Approval).where(Approval.ticket_id == t.id).order_by(Approval.id)).scalars()
    outs = db.execute(select(OutboxMessage).where(OutboxMessage.ticket_id == t.id)).scalars()
    audit(db, user, "ticket_view", "ticket", t.ref)
    return {**ticket_brief(db, t), "identifiers": t.identifiers,
            "messages": [{"direction": m.direction, "text": m.masked_text, "at": m.created_at.isoformat()} for m in msgs],
            "drafts": [{"id": d.id, "version": d.draft_version, "text": d.draft_text, "citations": d.citation_data,
                        "evidence_ids": d.evidence_ids, "investigation": d.investigation,
                        "prompt_version": d.prompt_version, "model_run_id": d.model_run_id,
                        "created_at": d.created_at.isoformat()} for d in drafts],
            "approvals": [{"decision": a.decision, "reviewer": db.get(User, a.reviewer_id).username,
                           "at": a.decided_at.isoformat(), "edit_summary": a.edit_summary, "note": a.review_note,
                           "original_text": a.original_text, "final_text": a.final_text} for a in apps],
            "deliveries": [{"status": o.status, "attempts": o.attempts, "sent_at": o.sent_at.isoformat() if o.sent_at
                            else None, "error": o.last_error} for o in outs]}


@router.post("/{ticket_id}/draft", status_code=202)
def regenerate(ticket_id: int, user: User = Depends(require("drafts.generate")), db: Session = Depends(get_db)):
    t = _load(db, user, ticket_id)
    if t.status not in ("REJECTED", "MANUAL_REPLY_NEEDED", "NEW"):
        raise HTTPException(409, f"ticket is {t.status}")
    import time
    queue.enqueue(db, "process_ticket", f"ticket:{t.id}:regen:{int(time.time())}", {"ticket_id": t.id})
    db.commit()
    audit(db, user, "draft_regenerate", "ticket", t.ref)
    return {"status": "accepted"}


def _act(fn, db, user, ticket_id, action, **kw):
    t = _load(db, user, ticket_id)
    try:
        out = fn(db, user, ticket_id, **kw)
    except aps.Forbidden as e:
        audit(db, user, action, "ticket", t.ref, "denied")
        raise HTTPException(403, str(e))
    except StateConflict as e:
        db.rollback()
        audit(db, user, action, "ticket", t.ref, "error", {"conflict": str(e)[:200]})
        raise HTTPException(409, str(e))
    except LookupError as e:
        raise HTTPException(404, str(e))
    return t, out


@router.post("/{ticket_id}/approve")
def approve(ticket_id: int, body: ApproveIn, user: User = Depends(require("drafts.approve")), db: Session = Depends(get_db)):
    t, a = _act(aps.approve, db, user, ticket_id, "draft_approve", draft_id=body.draft_id, final_text=body.final_text,
                note=body.note, confirm=body.confirm_send)
    audit(db, user, "draft_approve", "ticket", t.ref, "success", {"decision": a.decision, "edits": a.edit_summary})
    return {"ok": True, "decision": a.decision, "status": "APPROVED", "edit_summary": a.edit_summary}


@router.post("/{ticket_id}/reject")
def reject(ticket_id: int, body: RejectIn, user: User = Depends(require("drafts.reject")), db: Session = Depends(get_db)):
    t, a = _act(aps.reject, db, user, ticket_id, "draft_reject", draft_id=body.draft_id, reason=body.reason)
    audit(db, user, "draft_reject", "ticket", t.ref)
    return {"ok": True, "status": "REJECTED"}


@router.post("/{ticket_id}/manual-reply")
def manual(ticket_id: int, body: ManualReplyIn, user: User = Depends(require("tickets.manual_reply")),
           db: Session = Depends(get_db)):
    t, a = _act(aps.manual_reply, db, user, ticket_id, "manual_reply", text=body.text, note=body.note,
                confirm=body.confirm_send)
    audit(db, user, "manual_reply", "ticket", t.ref)
    return {"ok": True, "status": "APPROVED"}


@router.post("/{ticket_id}/close")
def close(ticket_id: int, user: User = Depends(require("tickets.close")), db: Session = Depends(get_db)):
    t, _ = _act(lambda db, u, tid: aps.close(db, u, tid), db, user, ticket_id, "ticket_close")
    audit(db, user, "ticket_close", "ticket", t.ref)
    return {"ok": True, "status": "CLOSED"}


@router.post("/{ticket_id}/reassign")
def reassign(ticket_id: int, body: ReassignIn, user: User = Depends(require("tickets.reassign")),
             db: Session = Depends(get_db)):
    t, _ = _act(lambda db, u, tid: aps.reassign(db, u, tid, body.user_id), db, user, ticket_id, "ticket_reassign")
    audit(db, user, "ticket_reassign", "ticket", t.ref, "success", {"to_user_id": body.user_id})
    return {"ok": True}
