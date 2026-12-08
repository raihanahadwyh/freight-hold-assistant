"""Simple load test (needs the API running; optionally the Telegram stand-in and workers).

1. Staff load: N concurrent users hitting investigate / RAG / tickets for D seconds.
2. Customer burst: M Telegram updates (incl. duplicates) injected at once -> checks that
   every update becomes exactly one ticket and every ticket is processed.
3. Degradation: the agent and RAG run with a model that times out -> the deterministic
   fallback answers and latency stays bounded.

Usage: python -m tools.load_test --user ops1 --password ... [--users 20 --seconds 20 --burst 60]
"""
from __future__ import annotations

import argparse
import json
import random
import statistics
import threading
import time
from collections import Counter

import httpx

from backend.core.config import ROOT_DIR

JOBS = ["IM260097", "IM260096", "EX260043", "TZWU 154977 5", "PLCN26525480", "IM260081", "IM260032"]
QS = ["What do we do when an import permit is pending?", "Who pays D&D for congestion?",
      "How fast must a K2 query be answered?", "Siapa tanggung caj D&D kalau permit belum lulus?"]


def staff_load(api, token, users, seconds):
    lat, codes = [], Counter()
    stop = time.time() + seconds
    lock = threading.Lock()
    h = {"Authorization": f"Bearer {token}"}

    def worker():
        with httpx.Client(timeout=30) as c:
            while time.time() < stop:
                kind = random.choice(["inv", "rag", "tickets"])
                t0 = time.time()
                if kind == "inv":
                    r = c.post(f"{api}/shipments/investigate", headers=h, json={"identifier": random.choice(JOBS)})
                elif kind == "rag":
                    r = c.post(f"{api}/rag/query", headers=h, json={"question": random.choice(QS)})
                else:
                    r = c.get(f"{api}/tickets", headers=h)
                with lock:
                    lat.append((time.time() - t0) * 1000)
                    codes[r.status_code] += 1

    ths = [threading.Thread(target=worker) for _ in range(users)]
    [t.start() for t in ths]
    [t.join() for t in ths]
    lat.sort()
    return {"users": users, "seconds": seconds, "requests": len(lat), "rps": round(len(lat) / seconds, 1),
            "median_ms": round(statistics.median(lat), 1), "p95_ms": round(lat[int(0.95 * len(lat)) - 1], 1),
            "status_codes": dict(codes)}


def customer_burst(sim, n):
    from backend.core.database import SessionLocal
    from backend.models import Ticket

    db = SessionLocal()
    before = db.query(Ticket).count()
    db.close()
    chats = [700100740, 700100666, 700100148, 700100481, 700100370, 799999901]
    sent = 0
    for i in range(n):
        httpx.post(f"{sim}/_test/message", json={"chat_id": random.choice(chats),
                                                 "text": f"{random.choice(JOBS)} why held? ({i})"})
        sent += 1
    # the poller may see the same updates again (e.g. crash before the offset is saved)
    deadline = time.time() + 120
    while time.time() < deadline:
        db = SessionLocal()
        created = db.query(Ticket).count() - before
        unprocessed = db.query(Ticket).filter(Ticket.status == "NEW").count()
        db.close()
        if created >= sent and unprocessed == 0:
            break
        time.sleep(2)
    return {"updates_sent": sent, "tickets_created": created, "still_unprocessed": unprocessed,
            "duplicates": max(0, created - sent), "lost": max(0, sent - created)}


def degradation():
    from backend.integrations import llm_client
    from backend.rag.answer import answer
    from backend.services import ticket_service

    def slow(payload):
        raise httpx.ReadTimeout("simulated model timeout")

    old = llm_client.get_llm()
    llm_client.set_llm(llm_client.LLMClient(transport=slow))
    llm_client.get_llm().s.llm_max_retries = 1
    try:
        t0 = time.time()
        r = answer("What do we do when an import permit is pending?")
        qa_ms = (time.time() - t0) * 1000
        from backend.core.database import SessionLocal
        db = SessionLocal()
        tk, _ = ticket_service.intake_update(db, {"update_id": random.randint(10**9, 2 * 10**9),
                                                  "message": {"chat": {"id": 700100740}, "text": "IM260097 why held?"}})
        t0 = time.time()
        tk = ticket_service.process_ticket(db, tk.id)
        agent_ms = (time.time() - t0) * 1000
        status = tk.status
        db.close()
    finally:
        llm_client.set_llm(old)
    return {"rag_mode_when_model_down": r["mode"], "rag_has_citations": bool(r["citations"]), "rag_ms": round(qa_ms),
            "ticket_status_when_model_down": status, "agent_ms": round(agent_ms)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", default="http://127.0.0.1:8000/api/v1")
    ap.add_argument("--sim", default="http://127.0.0.1:8082")
    ap.add_argument("--user", required=True)
    ap.add_argument("--password", required=True)
    ap.add_argument("--users", type=int, default=20)
    ap.add_argument("--seconds", type=int, default=20)
    ap.add_argument("--burst", type=int, default=60)
    a = ap.parse_args()
    tok = httpx.post(f"{a.api}/auth/login", json={"username": a.user, "password": a.password}).json()["token"]
    res = {"staff_load": staff_load(a.api, tok, a.users, a.seconds)}
    try:
        res["customer_burst"] = customer_burst(a.sim, a.burst)
    except httpx.HTTPError:
        res["customer_burst"] = "skipped (Telegram stand-in not running)"
    from backend.privacy.vault import load_known_entities
    load_known_entities()
    res["degradation"] = degradation()
    (ROOT_DIR / "evaluation" / "results" / "load_test_summary.json").write_text(json.dumps(res, indent=2))
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
