from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.core.database import get_db
from backend.core.dependencies import require
from backend.models import Notification, Ticket, User

router = APIRouter(prefix="/notifications", tags=["notifications"])


def _rows(db, user, statuses):
    q = select(Notification).where(Notification.status.in_(statuses)).order_by(Notification.id.desc()).limit(200)
    if user.role != "supervisor":
        q = q.where(Notification.recipient_user_id == user.id)
    out = []
    for n in db.execute(q).scalars():
        t = db.get(Ticket, n.ticket_id)
        out.append({"ticket_ref": t.ref if t else None, "type": n.notification_type, "status": n.status,
                    "attempts": n.attempts, "sent_at": n.sent_at.isoformat() if n.sent_at else None,
                    "recipient_user_id": n.recipient_user_id, "error": n.last_error})
    return out


@router.get("/pending")
def pending(user: User = Depends(require("notifications.view")), db: Session = Depends(get_db)):
    return {"notifications": _rows(db, user, ["PENDING"])}


@router.get("/history")
def history(user: User = Depends(require("notifications.view")), db: Session = Depends(get_db)):
    return {"notifications": _rows(db, user, ["SENT", "DEAD", "CANCELLED"])}
