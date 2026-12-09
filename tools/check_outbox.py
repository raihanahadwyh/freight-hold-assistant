"""Show the latest outgoing Telegram replies and why any were not sent.

Usage: python -m tools.check_outbox
Prints ticket ref, ticket status, outbox status, attempts, chat token and last error.
Chat ids are never printed (only their pseudonym tokens).
"""
from backend.core.database import SessionLocal
from backend.models import OutboxMessage, Ticket

if __name__ == "__main__":
    db = SessionLocal()
    rows = db.query(OutboxMessage).order_by(OutboxMessage.id.desc()).limit(10).all()
    if not rows:
        print("No replies in the outbox: nothing has been approved yet.")
    for m in rows:
        t = db.get(Ticket, m.ticket_id)
        print(f"{t.ref:<14} ticket={t.status:<20} outbox={m.status:<8} attempts={m.attempts} "
              f"chat={m.chat_token} error={m.last_error or '-'}")
    db.close()
