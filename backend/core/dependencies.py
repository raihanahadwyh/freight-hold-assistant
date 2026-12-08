"""FastAPI dependencies: current user, permission checks, rate limiting, audit."""
from __future__ import annotations

import threading
import time
from collections import defaultdict, deque

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from backend.core.config import get_settings
from backend.core.database import get_db
from backend.core.permissions import has_perm
from backend.core.security import session_user
from backend.models import AuditLog, User
from backend.privacy.detector import redact_for_log


class RateLimiter:
    """Sliding-window limiter keyed by user/IP (in-process; a shared store such as Redis
    would be used with several API workers - see docs/load_management.md)."""

    def __init__(self):
        self.hits: dict[str, deque] = defaultdict(deque)
        self.lock = threading.Lock()

    def check(self, key: str, limit: int, window: float = 60.0) -> bool:
        now = time.time()
        with self.lock:
            q = self.hits[key]
            while q and now - q[0] > window:
                q.popleft()
            if len(q) >= limit:
                return False
            q.append(now)
            return True


limiter = RateLimiter()


def audit(db: Session, user: User | None, action: str, resource_type: str | None = None,
          resource_id: str | None = None, result: str = "success", meta: dict | None = None) -> None:
    safe = {k: redact_for_log(str(v)) if isinstance(v, str) else v for k, v in (meta or {}).items()}
    db.add(AuditLog(actor_id=user.id if user else None, actor_role=user.role if user else None, action=action,
                    resource_type=resource_type, resource_id=str(resource_id) if resource_id is not None else None,
                    result=result, metadata_masked=safe))
    db.commit()


def _token(request: Request) -> str | None:
    h = request.headers.get("Authorization", "")
    if h.lower().startswith("bearer "):
        return h[7:].strip()
    return request.cookies.get("fha_session")


def current_user(request: Request, db: Session = Depends(get_db)) -> User:
    u = session_user(db, _token(request) or "")
    if u is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "authentication required")
    if not limiter.check(f"user:{u.id}", get_settings().api_rate_limit_per_minute):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "rate limit exceeded")
    request.state.user = u
    return u


def require(perm: str):
    def dep(request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)) -> User:
        if not has_perm(user.role, perm):
            audit(db, user, "authorization_denied", "permission", perm, "denied",
                  {"path": request.url.path, "method": request.method})
            raise HTTPException(status.HTTP_403_FORBIDDEN, "insufficient permission")
        return user
    return dep
