"""Read-only staff chatbot.

Routes a question to (a) ticket facts, answered with permission-filtered queries, or
(b) the procedures/closed-cases RAG with citations. It has no write path: it cannot
approve, reject, send, edit tickets, change roles or procedures - those words in a
question are answered with a pointer to the proper screen.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from backend.core.config import get_settings
from backend.core.permissions import has_perm
from backend.models import Shipment, Ticket, User
from backend.rag.answer import answer

WRITE_WORDS = r"\b(approve|reject|send|delete|change (the )?role|assign|reassign|close|edit|update (the )?procedure|" \
              r"lulus|hantar|padam)\b"
TICKET_WORDS = (r"\b(tickets?|tiket|overdue|assigned to|queue|drafts?|who is handling|handover|hand-over)\b|TCK-\d+|"
                r"\bpending (review|approval|replies|reply)\b|\bwaiting for (review|approval)\b|\bmanual repl(y|ies)\b")


def _visible(db: Session, user: User):
    from backend.api.v1.tickets import visible_tickets

    return visible_tickets(db, user)


def ticket_answer(db: Session, user: User, q: str) -> dict:
    if not (has_perm(user.role, "tickets.view_assigned") or has_perm(user.role, "tickets.view_all")):
        return {"route": "tickets", "answer": "Your role cannot see ticket details (admins see counts on the dashboard).",
                "tickets": []}
    tickets = _visible(db, user)
    ref = re.search(r"TCK-\d{6}", q.upper())
    now = datetime.now(timezone.utc)
    overdue_after = timedelta(minutes=get_settings().review_reminder_minutes)
    if ref:
        sel = [t for t in tickets if t.ref == ref.group(0)]
        if not sel:
            return {"route": "tickets", "answer": f"No ticket {ref.group(0)} that you are allowed to see.", "tickets": []}
    elif re.search(r"overdue|lewat|late", q, re.I):
        sel = [t for t in tickets if t.status == "PENDING_REVIEW" and t.pending_since and now - t.pending_since > overdue_after]
    elif re.search(r"manual", q, re.I):
        sel = [t for t in tickets if t.status == "MANUAL_REPLY_NEEDED"]
    elif re.search(r"pending|review|draft|approval|waiting", q, re.I):
        sel = [t for t in tickets if t.status == "PENDING_REVIEW"]
    elif re.search(r"\bmy\b|mine|saya", q, re.I):
        sel = [t for t in tickets if t.assigned_to == user.id and t.status not in ("CLOSED",)]
    else:
        sel = [t for t in tickets if t.status not in ("CLOSED",)]
    rows = []
    for t in sel[:25]:
        who = db.get(User, t.assigned_to).username if t.assigned_to else "unassigned"
        job = db.get(Shipment, t.shipment_id).job_no if t.shipment_id else None
        age = f"{int((now - t.pending_since).total_seconds() // 60)} min" if t.pending_since else ""
        rows.append({"ref": t.ref, "status": t.status, "assigned_to": who, "job_no": job, "waiting": age,
                     "reason": t.manual_reason})
    if not rows:
        text = "No matching tickets within what your role can see."
    else:
        text = f"{len(sel)} ticket(s): " + "; ".join(
            f"{r['ref']} {r['status']} ({r['assigned_to']}{', waiting ' + r['waiting'] if r['waiting'] else ''})"
            for r in rows[:10])
    return {"route": "tickets", "answer": text, "tickets": rows}


def ask(db: Session, user: User, q: str) -> dict:
    q = q.strip()[:500]
    if re.search(WRITE_WORDS, q, re.I) and re.search(TICKET_WORDS + r"|reply|role|procedure", q, re.I):
        return {"route": "refused_write", "read_only": True,
                "answer": "The chatbot is read-only. Approve, reject, send, reassign or edit from the Tickets / "
                          "Reply Approval / Admin screens, where your permissions are checked."}
    if re.search(TICKET_WORDS, q, re.I):
        return {**ticket_answer(db, user, q), "read_only": True}
    res = answer(q, include_cases=True)
    return {"route": "knowledge", "read_only": True, **res}
