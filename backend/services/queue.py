"""PostgreSQL-backed work queue: durable, idempotent, safe with several workers.

claim() uses SELECT ... FOR UPDATE SKIP LOCKED, so two workers never take the same task,
and tasks survive restarts. Failed tasks are retried with exponential backoff and moved
to DEAD (dead-letter) after max_attempts.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from backend.models import TaskQueue


def now():
    return datetime.now(timezone.utc)


def enqueue(db: Session, kind: str, key: str, payload: dict, delay_s: int = 0) -> None:
    db.execute(insert(TaskQueue).values(kind=kind, idempotency_key=key, payload=payload, status="PENDING",
                                        run_after=now() + timedelta(seconds=delay_s)).on_conflict_do_nothing())


def claim(db: Session, kind: str, limit: int = 5) -> list[TaskQueue]:
    # reclaim tasks stuck in RUNNING for >10 min (worker crashed)
    db.execute(text("UPDATE task_queue SET status='PENDING' WHERE status='RUNNING' AND run_after < now() - "
                    "interval '10 minutes'"))
    rows = db.execute(select(TaskQueue).where(TaskQueue.kind == kind, TaskQueue.status == "PENDING",
                                              TaskQueue.run_after <= now())
                      .order_by(TaskQueue.id).limit(limit).with_for_update(skip_locked=True)).scalars().all()
    for r in rows:
        r.status = "RUNNING"
        r.attempts += 1
        r.run_after = now()
    db.commit()
    return rows


def complete(db: Session, task: TaskQueue) -> None:
    task.status = "DONE"
    task.finished_at = now()
    db.commit()


def fail(db: Session, task: TaskQueue, err: str) -> None:
    task.last_error = err[:500]
    if task.attempts >= task.max_attempts:
        task.status = "DEAD"
    else:
        task.status = "PENDING"
        task.run_after = now() + timedelta(seconds=min(300, 5 * 2 ** task.attempts))
    db.commit()
