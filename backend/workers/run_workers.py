"""Background workers (one process, several loops):
  * telegram_poller  - getUpdates from the simulator/Telegram (when no webhook is used)
  * agent_worker     - processes queued tickets through the LangGraph agent
  * outbox_worker    - sends approved replies
  * reminder_worker  - schedules and sends review reminder e-mails
Every loop is restart-safe because all state lives in PostgreSQL.

Usage: python -m backend.workers.run_workers [--no-poll]
"""
from __future__ import annotations

import argparse
import threading
import time

from backend.core.config import get_settings
from backend.core.database import SessionLocal
from backend.core.logging import get_logger
from backend.integrations.telegram_client import TelegramClient, TelegramError
from backend.models import KeyValue
from backend.privacy.vault import load_known_entities
from backend.services import notification_service, queue, ticket_service
from backend.workers.outbox_worker import deliver_pending

log = get_logger("workers")
STOP = threading.Event()


def poll_telegram_once(client: TelegramClient) -> int:
    db = SessionLocal()
    try:
        kv = db.get(KeyValue, "telegram_offset")
        offset = int(kv.value) if kv else None
        updates = client.get_updates(offset=offset, timeout=0)
        n = 0
        for u in updates:
            try:
                _, created = ticket_service.intake_update(db, u)
                n += int(created)
            except ValueError:
                log.info("ignored unsupported update")
            # the offset is only advanced after the ticket is committed: no message is lost
            kv = db.get(KeyValue, "telegram_offset") or KeyValue(key="telegram_offset", value="0")
            kv.value = str(u["update_id"] + 1)
            db.merge(kv)
            db.commit()
        return n
    finally:
        db.close()


def agent_once() -> int:
    db = SessionLocal()
    try:
        tasks = queue.claim(db, "process_ticket", limit=4)
        for t in tasks:
            try:
                ticket_service.process_ticket(db, t.payload["ticket_id"])
                queue.complete(db, t)
            except Exception as e:
                db.rollback()
                queue.fail(db, t, f"{type(e).__name__}: {e}")
                log.info(f"agent task failed: {type(e).__name__}")
        return len(tasks)
    finally:
        db.close()


def _loop(name, fn, interval):
    while not STOP.is_set():
        try:
            fn()
        except TelegramError as e:
            log.info(f"{name}: telegram unavailable ({e})")
        except Exception as e:
            log.info(f"{name}: error {type(e).__name__}")
        STOP.wait(interval)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-poll", action="store_true", help="use the webhook instead of getUpdates")
    a = ap.parse_args()
    s = get_settings()
    load_known_entities()
    client = TelegramClient()
    loops = [("agent", agent_once, 1.0), ("outbox", lambda: _with_db(lambda db: deliver_pending(db, client)), 2.0),
             ("reminders", lambda: _with_db(notification_service.run_once), 30.0)]
    if not a.no_poll:
        loops.append(("telegram", lambda: poll_telegram_once(client), s.telegram_poll_interval_seconds))
    threads = [threading.Thread(target=_loop, args=l, daemon=True, name=l[0]) for l in loops]
    for t in threads:
        t.start()
    log.info(f"workers running: {[l[0] for l in loops]}")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        STOP.set()


def _with_db(fn):
    db = SessionLocal()
    try:
        return fn(db)
    finally:
        db.close()


if __name__ == "__main__":
    main()
