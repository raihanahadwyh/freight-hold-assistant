from collections import Counter
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.core.config import get_settings
from backend.core.database import get_db
from backend.core.dependencies import require
from backend.core.permissions import has_perm
from backend.models import Approval, AuditLog, OutboxMessage, ReplyDraft, Ticket, User

router = APIRouter(prefix="/dashboard", tags=["dashboard"])


def _overdue(t, now):
    return t.status == "PENDING_REVIEW" and t.pending_since and \
        now - t.pending_since > timedelta(minutes=get_settings().review_reminder_minutes)


@router.get("/summary")
def summary(user: User = Depends(require("dashboard.view")), db: Session = Depends(get_db)):
    from backend.api.v1.tickets import visible_tickets

    now = datetime.now(timezone.utc)
    if user.role == "admin":   # admin: counts only, no ticket contents
        counts = dict(db.execute(select(Ticket.status, func.count()).group_by(Ticket.status)).all())
        return {"role": "admin", "ticket_counts": counts,
                "users": db.execute(select(func.count(User.id))).scalar()}
    ts = visible_tickets(db, user)
    mine_pending = [t for t in ts if t.status == "PENDING_REVIEW" and (user.role == "supervisor" or
                                                                        t.assigned_to in (user.id, None))]
    out = {"role": user.role,
           "open_tickets": sum(t.status not in ("CLOSED",) for t in ts),
           "pending_review": len(mine_pending),
           "overdue_reviews": sum(_overdue(t, now) for t in ts),
           "manual_handovers": sum(t.status == "MANUAL_REPLY_NEEDED" for t in ts),
           "unknown_deliveries": db.execute(select(func.count(OutboxMessage.id)).where(
               OutboxMessage.status.in_(["UNKNOWN", "DEAD"]))).scalar(),
           "pending_list": [{"id": t.id, "ref": t.ref, "pending_since": t.pending_since.isoformat() if t.pending_since
                             else None, "overdue": bool(_overdue(t, now))} for t in mine_pending[:20]],
           "recent_audit": [{"ts": a.ts.isoformat(), "action": a.action, "result": a.result}
                            for a in db.execute(select(AuditLog).where(AuditLog.actor_id == user.id)
                                                .order_by(AuditLog.id.desc()).limit(8)).scalars()]}
    if has_perm(user.role, "dashboard.supervisor"):
        out["supervisor"] = supervisor_metrics(db)
    return out


def supervisor_metrics(db: Session) -> dict:
    """Bonus view: response times and common causes."""
    rows = db.execute(select(Ticket, Approval).join(Approval, Approval.ticket_id == Ticket.id)
                      .where(Approval.decision.in_(["approved", "edited", "manual_reply"]))).all()
    mins = sorted((a.decided_at - t.created_at).total_seconds() / 60 for t, a in rows if a.decided_at and t.created_at)
    causes = Counter()
    for d in db.execute(select(ReplyDraft)).scalars():
        c = (d.investigation or {}).get("likely_cause")
        if c:
            causes[c] += 1
    decisions = Counter(a.decision for _, a in rows)
    return {"approved_count": len(mins), "median_minutes_to_approval": mins[len(mins) // 2] if mins else None,
            "p90_minutes_to_approval": mins[int(len(mins) * 0.9)] if mins else None,
            "decisions": dict(decisions), "common_causes": causes.most_common(8)}


@router.get("/pending-reviews")
def pending(user: User = Depends(require("drafts.view")), db: Session = Depends(get_db)):
    from backend.api.v1.tickets import ticket_brief, visible_tickets

    return {"tickets": [ticket_brief(db, t) for t in visible_tickets(db, user, "PENDING_REVIEW")]}


@router.get("/overdue")
def overdue(user: User = Depends(require("drafts.view")), db: Session = Depends(get_db)):
    from backend.api.v1.tickets import ticket_brief, visible_tickets

    now = datetime.now(timezone.utc)
    return {"tickets": [ticket_brief(db, t) for t in visible_tickets(db, user) if _overdue(t, now)]}
