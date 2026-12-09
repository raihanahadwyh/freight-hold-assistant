"""Delivers approved replies from the transactional outbox to Telegram.

* Only rows created by an approval exist here - the agent cannot write to the outbox.
* The message is marked SENT only after Telegram returns ok with a message_id.
* Connection errors / 429 / 5xx are retried with backoff (the message was not accepted).
* A timeout is ambiguous (Telegram may have accepted it): the row becomes UNKNOWN and is
  NOT retried automatically; staff reconcile it from the dashboard. This prevents a
  customer receiving the same answer twice.
* Personal-data tokens are re-identified only here, only for the linked customer's own
  contact, immediately before sending; nothing re-identified is stored.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.core.logging import get_logger, masked_run_log
from backend.integrations.telegram_client import TelegramClient, TelegramError
from backend.models import OutboxMessage, TelegramLink, Ticket, TicketMessage
from backend.privacy.detector import TOKEN_RE
from backend.privacy.vault import get_vault
from backend.services.ticket_service import transition

log = get_logger("outbox")
MAX_ATTEMPTS = 6


def _now():
    return datetime.now(timezone.utc)


def _resolve_text(db: Session, msg: OutboxMessage) -> str:
    text = msg.text_masked
    toks = set(TOKEN_RE.findall(text))
    if not toks:
        return text
    allowed = set()
    if msg.telegram_link_id:
        link = db.get(TelegramLink, msg.telegram_link_id)
        if link and link.contact_token:
            allowed.add(link.contact_token)
    if toks - allowed:
        raise ValueError("reply contains personal-data tokens that may not be sent to this chat")
    vals = get_vault().reveal_many(list(toks))
    for k, v in vals.items():
        text = text.replace(k, v)
    return text


def _give_up(t: Ticket, m: OutboxMessage) -> None:
    """Sending failed for good: hand the ticket back to staff and say why (no chat id is logged)."""
    m.status = "DEAD"
    if t.status == "APPROVED":
        transition(t, "MANUAL_REPLY_NEEDED")
    log.info(f"reply for {t.ref} not sent: {m.last_error}")
    masked_run_log({"event": "reply_failed", "ticket": t.ref, "error": (m.last_error or "")[:120]})


def deliver_pending(db: Session, client: TelegramClient | None = None, limit: int = 20) -> dict:
    client = client or TelegramClient()
    stats = {"sent": 0, "retry": 0, "unknown": 0, "dead": 0}
    rows = db.execute(select(OutboxMessage).where(OutboxMessage.status == "PENDING",
                                                  OutboxMessage.next_attempt_at <= _now())
                      .order_by(OutboxMessage.id).limit(limit).with_for_update(skip_locked=True)).scalars().all()
    for m in rows:
        m.status, m.attempts = "SENDING", m.attempts + 1
        db.commit()
        t = db.get(Ticket, m.ticket_id, populate_existing=True)
        try:
            chat_id = get_vault().reveal(m.chat_token)
            if not chat_id:
                raise ValueError("chat id not resolvable")
            text = _resolve_text(db, m)
            res = client.send_message(int(chat_id), text)
            m.status, m.sent_at, m.telegram_message_id = "SENT", _now(), res.get("message_id")
            db.add(TicketMessage(ticket_id=t.id, direction="out", masked_text=m.text_masked))
            if t.status == "APPROVED":
                transition(t, "SENT")
            stats["sent"] += 1
            masked_run_log({"event": "reply_sent", "ticket": t.ref, "telegram_message_id": m.telegram_message_id})
        except TelegramError as e:
            m.last_error = str(e)[:300]
            if e.ambiguous:
                m.status = "UNKNOWN"
                stats["unknown"] += 1
            elif e.retryable and m.attempts < MAX_ATTEMPTS:
                m.status = "PENDING"
                m.next_attempt_at = _now() + timedelta(seconds=e.retry_after or min(300, 2 ** m.attempts))
                stats["retry"] += 1
            else:
                _give_up(t, m)
                stats["dead"] += 1
        except ValueError as e:
            m.last_error = str(e)[:300]
            _give_up(t, m)
            stats["dead"] += 1
        db.commit()
    return stats
