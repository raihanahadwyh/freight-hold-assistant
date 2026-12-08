from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.core.config import get_settings
from backend.core.database import get_db
from backend.core.dependencies import _token, audit, current_user, limiter
from backend.core.permissions import PERMISSIONS
from backend.core.security import authenticate, create_session, revoke_session
from backend.models import Ticket, User
from backend.schemas.api import LoginIn

router = APIRouter(prefix="/auth", tags=["auth"])


def user_dict(u: User) -> dict:
    return {"id": u.id, "username": u.username, "full_name": u.full_name, "role": u.role,
            "permissions": sorted(PERMISSIONS.get(u.role, []))}


def pending_for(db: Session, u: User) -> int:
    q = select(func.count(Ticket.id)).where(Ticket.status == "PENDING_REVIEW")
    if u.role == "operations":
        q = q.where((Ticket.assigned_to == u.id) | (Ticket.assigned_to.is_(None)))
    elif u.role != "supervisor":
        return 0
    return db.execute(q).scalar() or 0


@router.post("/login")
def login(body: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)):
    ip = request.client.host if request.client else "unknown"
    if not limiter.check(f"login:{ip}", get_settings().login_rate_limit_per_minute):
        raise HTTPException(429, "too many login attempts")
    u, why = authenticate(db, body.username, body.password)
    if u is None:
        audit(db, None, "login", "user", body.username[:64], "denied", {"reason": why})
        raise HTTPException(401, "invalid credentials" if why != "locked" else "account temporarily locked")
    token = create_session(db, u)
    audit(db, u, "login", "user", u.id, "success")
    response.set_cookie("fha_session", token, httponly=True, samesite="strict",
                        secure=get_settings().app_env == "production", max_age=get_settings().session_ttl_minutes * 60)
    return {"token": token, "user": user_dict(u), "pending_reviews": pending_for(db, u)}


@router.post("/logout")
def logout(request: Request, response: Response, user: User = Depends(current_user), db: Session = Depends(get_db)):
    revoke_session(db, _token(request) or "")
    response.delete_cookie("fha_session")
    audit(db, user, "logout", "user", user.id)
    return {"ok": True}


@router.get("/me")
def me(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return {"user": user_dict(user), "pending_reviews": pending_for(db, user)}
