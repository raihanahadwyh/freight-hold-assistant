"""Passwords (Argon2id), server-side sessions and login throttling."""
from __future__ import annotations

import hashlib
import re
import secrets
from datetime import datetime, timedelta, timezone

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError, VerifyMismatchError
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.core.config import get_settings
from backend.models import User, UserSession

_ph = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=2)   # Argon2id
MAX_FAILED = 5
LOCK_MINUTES = 15


def hash_password(pw: str) -> str:
    return _ph.hash(pw)


def verify_password(pw: str, hashed: str) -> bool:
    try:
        return _ph.verify(hashed, pw)
    except (VerifyMismatchError, VerificationError, Exception):
        return False


def password_problems(pw: str) -> list[str]:
    p = []
    if len(pw) < 12:
        p.append("at least 12 characters")
    if not re.search(r"[A-Za-z]", pw) or not re.search(r"\d", pw):
        p.append("letters and digits")
    return p


def _now():
    return datetime.now(timezone.utc)


def _token_hash(token: str) -> str:
    return hashlib.sha256((get_settings().session_secret + token).encode()).hexdigest()


def authenticate(db: Session, username: str, password: str) -> tuple[User | None, str]:
    u = db.execute(select(User).where(User.username == username)).scalar_one_or_none()
    if u is None:
        verify_password(password, _ph.hash("timing-equaliser"))   # similar timing for unknown users
        return None, "invalid"
    if not u.is_active:
        return None, "inactive"
    if u.locked_until and u.locked_until > _now():
        return None, "locked"
    if not verify_password(password, u.password_hash):
        u.failed_logins += 1
        if u.failed_logins >= MAX_FAILED:
            u.locked_until = _now() + timedelta(minutes=LOCK_MINUTES)
            u.failed_logins = 0
        db.commit()
        return None, "invalid"
    u.failed_logins = 0
    u.locked_until = None
    if _ph.check_needs_rehash(u.password_hash):
        u.password_hash = hash_password(password)
    db.commit()
    return u, "ok"


def create_session(db: Session, user: User) -> str:
    token = secrets.token_urlsafe(32)
    db.add(UserSession(token_hash=_token_hash(token), user_id=user.id,
                       expires_at=_now() + timedelta(minutes=get_settings().session_ttl_minutes)))
    db.commit()
    return token


def session_user(db: Session, token: str) -> User | None:
    if not token:
        return None
    s = db.execute(select(UserSession).where(UserSession.token_hash == _token_hash(token))).scalar_one_or_none()
    if s is None or s.revoked or s.expires_at < _now():
        return None
    u = db.get(User, s.user_id)
    return u if u and u.is_active else None


def revoke_session(db: Session, token: str) -> None:
    s = db.execute(select(UserSession).where(UserSession.token_hash == _token_hash(token))).scalar_one_or_none()
    if s:
        s.revoked = True
        db.commit()


def revoke_all_sessions(db: Session, user_id: int) -> None:
    for s in db.execute(select(UserSession).where(UserSession.user_id == user_id)).scalars():
        s.revoked = True
    db.commit()
