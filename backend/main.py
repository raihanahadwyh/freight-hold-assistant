"""FastAPI application entry point.

Run: uvicorn backend.main:app --host 127.0.0.1 --port 8000
"""
from __future__ import annotations

import time
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from backend.api.v1 import (admin, auth, dashboard, documents, notifications, rag, shipments, staff_chat,
                            telegram, tickets)
from backend.core.config import get_settings
from backend.core.database import db_healthy, init_db
from backend.core.logging import get_logger
from backend.privacy.vault import load_known_entities

log = get_logger("api")


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    n = load_known_entities()
    log.info(f"api started; known entities loaded: {n}")
    yield


app = FastAPI(title="Freight Hold Assistant API", version="1.0.0", lifespan=lifespan,
              docs_url="/docs" if get_settings().app_env != "production" else None)


@app.middleware("http")
async def security_headers_and_trace(request: Request, call_next):
    rid = uuid.uuid4().hex[:12]
    t0 = time.time()
    try:
        resp = await call_next(request)
    except Exception as e:  # never leak internals
        log.info(f"unhandled error {type(e).__name__} on {request.url.path} rid={rid}")
        resp = JSONResponse({"detail": "internal error", "request_id": rid}, status_code=500)
    resp.headers["X-Request-ID"] = rid
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers["Cache-Control"] = resp.headers.get("Cache-Control", "no-store")
    # path only (no query string: signed links carry signatures)
    log.info(f"{request.method} {request.url.path} {resp.status_code} {int((time.time() - t0) * 1000)}ms rid={rid}")
    return resp


PREFIX = "/api/v1"
for r in (auth.router, dashboard.router, shipments.router, documents.router, rag.router, tickets.router,
          telegram.router, notifications.router, staff_chat.router, admin.router):
    app.include_router(r, prefix=PREFIX)


@app.get("/health")
def health():
    from backend.integrations.llm_client import get_llm

    return {"status": "ok" if db_healthy() else "degraded", "database": db_healthy(),
            "llm_provider": get_settings().llm_provider, "llm_enabled": get_llm().enabled,
            "embedding_provider": get_settings().embedding_provider}
