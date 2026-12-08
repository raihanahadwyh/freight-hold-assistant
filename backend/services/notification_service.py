"""Review reminders: one e-mail per (ticket, draft, recipient), durable across restarts.

A draft that has waited longer than REVIEW_REMINDER_MINUTES gets a reminder to the
assigned reviewer and every active supervisor. The unique idempotency key stops
duplicates; PENDING rows are retried with backoff and become DEAD after 5 attempts.
The e-mail contains only the ticket reference and a link - no customer data.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from backend.core.config import get_settings
from backend.core.logging import get_logger, masked_run_log
from backend.integrations.smtp_client import send_email
from backend.models import Notification, Ticket, User
from backend.services.ticket_service import latest_draft

log = get_logger("reminders")
MAX_ATTEMPTS = 5
SUBJECT = "Freight Hold Assistant: Pending Reply Review"


def now():
    return datetime.now(timezone.utc)


def schedule_due_reminders(db: Session) -> int:
    s = get_settings()
    cutoff = now() - timedelta(minutes=s.review_reminder_minutes)
    due = db.execute(select(Ticket).where(Ticket.status == "PENDING_REVIEW", Ticket.pending_since <= cutoff)).scalars().all()
    sups = db.execute(select(User).where(User.role == "supervisor", User.is_active)).scalars().all()
    created = 0
    for t in due:
        d = latest_draft(db, t.id)
        if d is None:
            continue
        recipients = {u.id for u in sups}
        if t.assigned_to:
            recipients.add(t.assigned_to)
        for uid in recipients:
            res = db.execute(insert(Notification).values(
                ticket_id=t.id, notification_type="review_reminder", recipient_user_id=uid,
                idempotency_key=f"reminder:{t.id}:{d.id}:{uid}", status="PENDING").on_conflict_do_nothing())
            created += res.rowcount or 0
    db.commit()
    return created


def email_body(ticket_ref: str, ticket_id: int) -> str:
    url = f"{get_settings().public_app_url.rstrip('/')}/Tickets?ticket={ticket_id}"
    return ("A customer reply is waiting for review.\n\n"
            f"Ticket reference: {ticket_ref}\n\n"
            "Please sign in to review the proposed response.\n\n"
            f"Open the application to view the ticket: {url}\n")


def send_pending(db: Session) -> dict:
    stats = {"sent": 0, "failed": 0, "dead": 0}
    rows = db.execute(select(Notification).where(Notification.status == "PENDING", Notification.next_attempt_at <= now())
                      .limit(50).with_for_update(skip_locked=True)).scalars().all()
    for n in rows:
        t = db.get(Ticket, n.ticket_id, populate_existing=True)
        u = db.get(User, n.recipient_user_id)
        if t is None or u is None or t.status != "PENDING_REVIEW":
            n.status = "CANCELLED"
            continue
        try:
            send_email([u.email], SUBJECT, email_body(t.ref, t.id))
            n.status, n.sent_at = "SENT", now()
            stats["sent"] += 1
            masked_run_log({"event": "reminder_sent", "ticket": t.ref, "recipient_role": u.role})
        except Exception as e:
            n.attempts += 1
            n.last_error = type(e).__name__
            if n.attempts >= MAX_ATTEMPTS:
                n.status = "DEAD"
                stats["dead"] += 1
            else:
                n.next_attempt_at = now() + timedelta(seconds=min(600, 15 * 2 ** n.attempts))
                stats["failed"] += 1
    db.commit()
    return stats


def run_once(db: Session) -> dict:
    created = schedule_due_reminders(db)
    out = send_pending(db)
    out["scheduled"] = created
    return out
