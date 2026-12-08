"""Minimal stand-in for the capstone Telegram simulator (only for automated tests and
for running the demo where Docker is unavailable). Implements getMe, getUpdates,
sendMessage, setWebhook, deleteWebhook, getWebhookInfo under /bot<token>/<method>,
plus /_test/* helpers to inject customer messages and read bot replies.

Run: uvicorn tests.fakes.telegram_sim:app --port 8082
"""
from __future__ import annotations

import itertools
import threading

from fastapi import FastAPI, Request

app = FastAPI()
LOCK = threading.Lock()
UPDATES: list[dict] = []
SENT: list[dict] = []
_uid = itertools.count(1000)
_mid = itertools.count(1)
FAIL_NEXT_SEND = {"mode": None}     # None / "500" / "timeout"


@app.post("/bot{token}/{method}")
async def bot(token: str, method: str, request: Request):
    body = await request.json() if (await request.body()) else {}
    if method == "getMe":
        return {"ok": True, "result": {"id": 1, "is_bot": True, "username": "fha_test_bot"}}
    if method == "getUpdates":
        off = body.get("offset") or 0
        with LOCK:
            return {"ok": True, "result": [u for u in UPDATES if u["update_id"] >= off]}
    if method == "sendMessage":
        mode = FAIL_NEXT_SEND["mode"]
        if mode == "500":
            FAIL_NEXT_SEND["mode"] = None
            from fastapi.responses import JSONResponse
            return JSONResponse({"ok": False, "description": "server error"}, status_code=500)
        with LOCK:
            m = {"message_id": next(_mid), "chat": {"id": body["chat_id"]}, "text": body["text"]}
            SENT.append(m)
        return {"ok": True, "result": m}
    if method in ("setWebhook", "deleteWebhook"):
        return {"ok": True, "result": True}
    if method == "getWebhookInfo":
        return {"ok": True, "result": {"url": ""}}
    return {"ok": False, "description": "unknown method"}


@app.post("/_test/message")
async def inject(request: Request):
    b = await request.json()
    with LOCK:
        u = {"update_id": next(_uid), "message": {"message_id": next(_mid), "chat": {"id": int(b["chat_id"])},
                                                   "text": b["text"], "date": 0}}
        UPDATES.append(u)
    return u


@app.get("/_test/sent")
def sent():
    with LOCK:
        return SENT


@app.post("/_test/reset")
def reset():
    with LOCK:
        UPDATES.clear()
        SENT.clear()
    return {"ok": True}
