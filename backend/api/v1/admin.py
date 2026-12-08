from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.core.config import get_settings
from backend.core.database import get_db
from backend.core.dependencies import audit, current_user, require
from backend.core.permissions import has_perm
from backend.models import AuditLog, Customer, ProcedureVersion, TelegramLink, User
from backend.schemas.api import TelegramLinkIn, UserIn, UserPatch
from backend.services import admin_service as adm

router = APIRouter(tags=["admin"])


@router.get("/admin/users")
def users(user: User = Depends(require("users.manage")), db: Session = Depends(get_db)):
    return {"users": [{"id": u.id, "username": u.username, "full_name": u.full_name, "role": u.role,
                       "is_active": u.is_active} for u in db.execute(select(User).order_by(User.id)).scalars()]}


@router.get("/staff")
def staff(user: User = Depends(require("tickets.reassign")), db: Session = Depends(get_db)):
    return {"users": [{"id": u.id, "username": u.username, "role": u.role} for u in
                      db.execute(select(User).where(User.is_active, User.role.in_(["operations", "supervisor"]))).scalars()]}


@router.post("/admin/users", status_code=201)
def create(body: UserIn, user: User = Depends(require("users.manage")), db: Session = Depends(get_db)):
    try:
        u = adm.create_user(db, body.username, body.full_name, body.email, body.role, body.password)
    except adm.AdminError as e:
        raise HTTPException(422, str(e))
    audit(db, user, "user_create", "user", u.id, "success", {"role": u.role})
    return {"id": u.id}


@router.patch("/admin/users/{user_id}")
def patch(user_id: int, body: UserPatch, user: User = Depends(require("users.manage")), db: Session = Depends(get_db)):
    if user_id == user.id and (body.role not in (None, "admin") or body.is_active is False):
        raise HTTPException(409, "you cannot demote or deactivate yourself")
    try:
        u = adm.update_user(db, user_id, role=body.role, is_active=body.is_active, password=body.password)
    except adm.AdminError as e:
        raise HTTPException(422, str(e))
    audit(db, user, "user_update", "user", u.id, "success", {"role": body.role, "is_active": body.is_active,
                                                            "password_changed": bool(body.password)})
    return {"ok": True}


@router.get("/admin/telegram-links")
def list_links(user: User = Depends(require("telegram.link")), db: Session = Depends(get_db)):
    out = []
    for l in db.execute(select(TelegramLink)).scalars():
        c = db.get(Customer, l.customer_id)
        out.append({"id": l.id, "party_id": c.party_id if c else None, "chat_token": l.chat_token,
                    "active": l.is_active, "linked_at": l.linked_at.isoformat()})
    return {"links": out}


@router.post("/admin/telegram-links", status_code=201)
def link(body: TelegramLinkIn, user: User = Depends(require("telegram.link")), db: Session = Depends(get_db)):
    try:
        l = adm.link_chat(db, user, body.chat_id, body.party_id, body.contact_name, body.verification_note)
    except adm.AdminError as e:
        raise HTTPException(422, str(e))
    audit(db, user, "telegram_link", "telegram_link", l.id, "success", {"party_id": body.party_id})
    return {"id": l.id, "chat_token": l.chat_token}


@router.delete("/admin/telegram-links/{link_id}")
def unlink(link_id: int, user: User = Depends(require("telegram.link")), db: Session = Depends(get_db)):
    try:
        adm.unlink_chat(db, link_id)
    except adm.AdminError as e:
        raise HTTPException(404, str(e))
    audit(db, user, "telegram_unlink", "telegram_link", link_id)
    return {"ok": True}


@router.get("/admin/procedures")
def procedures(user: User = Depends(require("procedures.manage")), db: Session = Depends(get_db)):
    return {"procedures": [{"doc_code": p.doc_code, "version": p.version, "title": p.title, "status": p.status,
                            "is_current": p.is_current, "effective": p.effective_date, "needs_review": p.needs_review,
                            "review_note": p.review_note} for p in
                           db.execute(select(ProcedureVersion).order_by(ProcedureVersion.doc_code,
                                                                         ProcedureVersion.version)).scalars()]}


@router.post("/admin/procedures", status_code=202)
async def upload_procedure(doc_code: str = Form(pattern=r"^[A-Z]{3}(-[A-Z]{3})?-\d{2}$"),
                           version: str = Form(pattern=r"^\d{1,3}$"), title: str = Form(max_length=128),
                           effective_date: str = Form(pattern=r"^\d{2}/\d{2}/\d{4}$"), file: UploadFile = File(...),
                           user: User = Depends(require("procedures.manage")), db: Session = Depends(get_db)):
    """Register a new procedure version: the PDF is validated (type, size, header), the
    register row is appended, the previous version is marked Superseded, and the index is rebuilt."""
    import csv
    import io

    import pymupdf

    data = await file.read()
    if len(data) > get_settings().max_upload_mb * 1024 * 1024 or not data.startswith(b"%PDF-"):
        raise HTTPException(422, "only PDF files up to the size limit are accepted")
    try:
        first = pymupdf.open(stream=data, filetype="pdf")[0].get_text().replace("\n", " ")
    except Exception:
        raise HTTPException(422, "unreadable PDF")
    from backend.rag.version_filter import HEADER_RE

    m = HEADER_RE.search(first)
    if not m or m.group(1) != doc_code or m.group(2) != version or m.group(4).lower() != "current":
        raise HTTPException(422, "document header must state this code, version and Status: Current")
    proc_dir = get_settings().company_dir / "procedures"
    safe_name = f"{doc_code}_v{version}_{''.join(ch for ch in title if ch.isalnum())[:30]}.pdf"
    target = (proc_dir / safe_name).resolve()
    if proc_dir.resolve() not in target.parents or target.exists():
        raise HTTPException(409, "file exists or invalid name")
    target.write_bytes(data)
    reg = proc_dir / "PROCEDURE_REGISTER.csv"
    rows = list(csv.DictReader(io.StringIO(reg.read_text(encoding="utf-8"))))
    for r in rows:
        if r["doc_code"] == doc_code and r["status"] == "Current":
            r["status"] = "Superseded"
    rows.append({"doc_code": doc_code, "version": version, "title": title, "effective_date": effective_date,
                 "status": "Current", "file": safe_name})
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=["doc_code", "version", "title", "effective_date", "status", "file"])
    w.writeheader()
    w.writerows(rows)
    reg.write_text(buf.getvalue(), encoding="utf-8")
    from backend.rag.indexer import build_index

    stats = build_index()
    audit(db, user, "procedure_update", "procedure", f"{doc_code} v{version}", "success",
          {"chunks": stats.get("chunks_current_procedures")})
    return {"status": "indexed", "stats": stats}


@router.get("/audit")
def audit_search(action: str | None = Query(None, max_length=64), limit: int = Query(100, le=500),
                 user: User = Depends(current_user), db: Session = Depends(get_db)):
    q = select(AuditLog).order_by(AuditLog.id.desc()).limit(limit)
    if action:
        q = q.where(AuditLog.action == action)
    if has_perm(user.role, "audit.view_all"):
        pass
    elif has_perm(user.role, "audit.view_admin"):
        q = q.where(AuditLog.action.in_(["login", "logout", "user_create", "user_update", "telegram_link",
                                         "telegram_unlink", "procedure_update", "authorization_denied",
                                         "ingestion_requested"]))
    elif has_perm(user.role, "audit.view_own"):
        q = q.where(AuditLog.actor_id == user.id)
    else:
        raise HTTPException(403, "insufficient permission")
    rows = db.execute(q).scalars().all()
    names = {u.id: u.username for u in db.execute(select(User)).scalars()}
    return {"events": [{"ts": a.ts.isoformat(), "actor": names.get(a.actor_id), "role": a.actor_role,
                        "action": a.action, "resource": f"{a.resource_type}:{a.resource_id}", "result": a.result,
                        "meta": a.metadata_masked} for a in rows]}
