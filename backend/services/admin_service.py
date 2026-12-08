"""Admin operations: users and Telegram chat links (both audited by the API layer)."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.core.security import hash_password, password_problems, revoke_all_sessions
from backend.models import Customer, TelegramLink, User
from backend.models.user import ROLES
from backend.privacy.detector import KNOWN
from backend.privacy.vault import get_vault
from backend.services.ticket_service import chat_hash


class AdminError(Exception):
    pass


def create_user(db: Session, username: str, full_name: str, email: str, role: str, password: str) -> User:
    if role not in ROLES:
        raise AdminError("unknown role")
    probs = password_problems(password)
    if probs:
        raise AdminError("password needs " + ", ".join(probs))
    if db.execute(select(User).where(User.username == username)).scalar_one_or_none():
        raise AdminError("username exists")
    u = User(username=username, full_name=full_name, email=email, role=role, password_hash=hash_password(password))
    db.add(u)
    db.commit()
    return u


def update_user(db: Session, user_id: int, *, role: str | None = None, is_active: bool | None = None,
                password: str | None = None) -> User:
    u = db.get(User, user_id)
    if u is None:
        raise AdminError("user not found")
    if role is not None:
        if role not in ROLES:
            raise AdminError("unknown role")
        u.role = role
    if is_active is not None:
        u.is_active = is_active
    if password:
        probs = password_problems(password)
        if probs:
            raise AdminError("password needs " + ", ".join(probs))
        u.password_hash = hash_password(password)
    db.commit()
    if role is not None or is_active is False or password:
        revoke_all_sessions(db, u.id)
    return u


def link_chat(db: Session, admin: User, chat_id: str | int, party_id: str, contact_name: str | None = None,
              note: str = "") -> TelegramLink:
    """Link a Telegram chat to a customer after the admin has verified it (e.g. a call-back
    to the phone number in the party master). The raw chat id is stored encrypted."""
    cust = db.execute(select(Customer).where(Customer.party_id == party_id)).scalar_one_or_none()
    if cust is None:
        raise AdminError("customer not found")
    vault = get_vault()
    h = chat_hash(chat_id)
    link = db.execute(select(TelegramLink).where(TelegramLink.chat_id_hash == h)).scalar_one_or_none()
    contact_token = None
    if contact_name:
        KNOWN.add(contact_name, "PERSON")
        contact_token = vault.token_for("PERSON", contact_name)
    chat_token = vault.token_for("CHATID", str(chat_id))
    if link is None:
        link = TelegramLink(customer_id=cust.id, chat_id_hash=h, chat_id_enc=vault.encrypt(str(chat_id)),
                            chat_token=chat_token, contact_token=contact_token, linked_by=admin.id,
                            verification_note=note[:250], is_active=True)
        db.add(link)
    else:
        link.customer_id, link.is_active, link.linked_by = cust.id, True, admin.id
        link.contact_token = contact_token or link.contact_token
        link.verification_note = note[:250]
    db.commit()
    vault.flush()
    return link


def unlink_chat(db: Session, link_id: int) -> None:
    link = db.get(TelegramLink, link_id)
    if link is None:
        raise AdminError("link not found")
    link.is_active = False
    db.commit()
