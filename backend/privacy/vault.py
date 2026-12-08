"""Encrypted token vault.

token  = "[KIND_<hmac8>]" where hmac8 = HMAC-SHA256(PSEUDONYM_SECRET, kind|normalised value)[:8]
         -> stable (the same person gets the same token in every source, which keeps linking
            possible) but not guessable without the secret.
value  = Fernet(AES-128-CBC + HMAC) ciphertext under TOKEN_VAULT_KEY.

Only `backend.privacy` code calls `reveal()`, and only for authorised staff views or for
the final Telegram send after human approval. The LLM graph has no tool that reaches it.
"""
from __future__ import annotations

import hashlib
import hmac
import re
import threading

from cryptography.fernet import Fernet
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from backend.core.config import get_settings
from backend.core.database import SessionLocal

KIND_PREFIX = {"PERSON": "PERSON", "ORG": "ORG", "PHONE": "PHONE", "EMAIL": "EMAIL", "NRIC": "NRIC",
               "ADDRESS": "ADDRESS", "BANK": "BANK", "VEHICLE": "VEHICLE", "CHATID": "CHATID",
               "PASSPORT": "PASSPORT", "REGNO": "ORG", "STAFF": "STAFF", "SIGNATURE": "SIGNATURE"}


def _norm(value: str) -> str:
    return re.sub(r"[\s\-().+]", "", value).lower()


class TokenVault:
    def __init__(self):
        s = get_settings()
        if not s.token_vault_key:
            raise RuntimeError("TOKEN_VAULT_KEY must be set (see .env.example)")
        self._f = Fernet(s.token_vault_key.encode())
        self._secret = s.pseudonym_secret.encode()
        self._cache: dict[str, str] = {}       # value_hmac -> token
        self._pending: dict[str, tuple] = {}
        self._lock = threading.Lock()

    def value_hmac(self, kind: str, value: str) -> str:
        k = KIND_PREFIX.get(kind, kind)
        return hmac.new(self._secret, f"{k}|{_norm(value)}".encode(), hashlib.sha256).hexdigest()

    def token_for(self, kind: str, value: str) -> str:
        prefix = KIND_PREFIX.get(kind, kind)
        h = self.value_hmac(kind, value)
        with self._lock:
            tok = self._cache.get(h)
            if tok:
                return tok
            tok = f"[{prefix}_{h[:8]}]"
            self._cache[h] = tok
            self._pending[h] = (tok, prefix, self._f.encrypt(value.encode()).decode())
        return tok

    def flush(self) -> int:
        """Persist new tokens (batched, idempotent)."""
        from backend.models.audit import VaultEntry

        with self._lock:
            rows = list(self._pending.items())
            self._pending.clear()
        if not rows:
            return 0
        db = SessionLocal()
        try:
            for i in range(0, len(rows), 500):
                chunk = rows[i:i + 500]
                stmt = insert(VaultEntry).values([
                    {"token": t, "kind": k, "value_hmac": h, "ciphertext": c} for h, (t, k, c) in chunk
                ]).on_conflict_do_nothing()
                db.execute(stmt)
            db.commit()
        finally:
            db.close()
        return len(rows)

    def reveal(self, token: str) -> str | None:
        from backend.models.audit import VaultEntry

        db = SessionLocal()
        try:
            row = db.execute(select(VaultEntry).where(VaultEntry.token == token)).scalar_one_or_none()
            if row is None:
                with self._lock:
                    pend = [v for v in self._pending.values() if v[0] == token]
                if pend:
                    return self._f.decrypt(pend[0][2].encode()).decode()
                return None
            return self._f.decrypt(row.ciphertext.encode()).decode()
        finally:
            db.close()

    def reveal_many(self, tokens: list[str]) -> dict[str, str]:
        from backend.models.audit import VaultEntry

        if not tokens:
            return {}
        db = SessionLocal()
        try:
            rows = db.execute(select(VaultEntry).where(VaultEntry.token.in_(set(tokens)))).scalars().all()
            return {r.token: self._f.decrypt(r.ciphertext.encode()).decode() for r in rows}
        finally:
            db.close()

    def iter_known_values(self):
        """Decrypt all entries (used once at start-up to rebuild the in-memory detector)."""
        from backend.models.audit import VaultEntry

        db = SessionLocal()
        try:
            for r in db.execute(select(VaultEntry)).scalars():
                yield r.kind, self._f.decrypt(r.ciphertext.encode()).decode()
        finally:
            db.close()

    def encrypt(self, value: str) -> str:
        return self._f.encrypt(value.encode()).decode()

    def decrypt(self, value: str) -> str:
        return self._f.decrypt(value.encode()).decode()

    def keyed_hash(self, value: str) -> str:
        return hmac.new(self._secret, value.encode(), hashlib.sha256).hexdigest()


_vault: TokenVault | None = None


def get_vault() -> TokenVault:
    global _vault
    if _vault is None:
        _vault = TokenVault()
    return _vault


def reset_vault():
    global _vault
    _vault = None


def load_known_entities() -> int:
    """Rebuild the in-memory known-entity detector from the encrypted vault (start-up)."""
    from backend.privacy.detector import KNOWN

    n = 0
    try:
        for kind, value in get_vault().iter_known_values():
            if kind in ("PERSON", "ORG", "PHONE", "EMAIL", "ADDRESS", "NRIC", "CHATID", "STAFF"):
                KNOWN.add(value, kind)
                n += 1
    except Exception:  # vault not initialised yet
        return 0
    return n
