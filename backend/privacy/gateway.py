"""Privacy gateway: the mandatory boundary between protected data and any model.

* `mask()` / `mask_record()` - used by ingestion and Telegram intake.
* `assert_safe_for_external()` - called by the LLM and embedding clients immediately
  before a request leaves the process. It re-scans the *serialised* payload; any
  residual personal data, image bytes or vault access blocks the call (fail closed).
* Every check is counted so the leak test can report what was inspected.
"""
from __future__ import annotations

import json
import re
import threading
from collections import Counter
from dataclasses import dataclass, field

from backend.core.config import get_settings
from backend.privacy.detector import TOKEN_RE, detect
from backend.privacy.masker import MaskResult, mask_text, mask_value


class PrivacyBlocked(Exception):
    """Raised when a payload would leak personal data to an external service."""


BINARY_HINTS = re.compile(r"(data:image/|base64,|\x89PNG|%PDF-|JFIF)")
ALLOWED_RESIDUAL_KINDS = {"REGNO"}   # company registration numbers are not personal data


@dataclass
class GatewayStats:
    checks: int = 0
    blocked: int = 0
    by_kind: Counter = field(default_factory=Counter)


class PrivacyGateway:
    def __init__(self):
        self.stats = GatewayStats()
        self._lock = threading.Lock()

    # ---- masking ----
    def mask(self, text: str | None) -> MaskResult:
        if not get_settings().privacy_masking_enabled:
            raise PrivacyBlocked("privacy masking is disabled; refusing to process")
        return mask_text(text)

    def mask_record(self, record: dict, policy: dict[str, str]) -> dict:
        """policy: field -> PERSON/PHONE/... (tokenise), 'drop', 'free_text' (detect), 'keep'."""
        out = {}
        for k, v in record.items():
            rule = policy.get(k, "free_text")
            if rule == "drop":
                continue
            if rule == "keep" or v is None:
                out[k] = v
            elif rule == "free_text":
                out[k] = self.mask(str(v)).text
            else:
                out[k] = mask_value(str(v), rule)
        return out

    # ---- validation ----
    def residual(self, text: str) -> list:
        return [s for s in detect(text)
                if not TOKEN_RE.fullmatch(s.value) and s.kind not in ALLOWED_RESIDUAL_KINDS]

    def assert_safe_for_external(self, payload, destination: str) -> str:
        """Serialise and inspect an outbound payload. Returns the serialised text."""
        s = get_settings()
        text = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False, default=str)
        with self._lock:
            self.stats.checks += 1
        if s.external_ai_allow_unmasked_data:
            return text
        problems = []
        if BINARY_HINTS.search(text):
            problems.append("binary/image content")
        if "vault" in text.lower() and "ciphertext" in text.lower():
            problems.append("vault content")
        res = self.residual(text)
        if res:
            problems.append("personal data: " + ",".join(sorted({r.kind for r in res})))
        if problems:
            with self._lock:
                self.stats.blocked += 1
                for r in res:
                    self.stats.by_kind[r.kind] += 1
            raise PrivacyBlocked(f"blocked outbound payload to {destination}: {'; '.join(problems)}")
        return text


_gateway: PrivacyGateway | None = None


def get_gateway() -> PrivacyGateway:
    global _gateway
    if _gateway is None:
        _gateway = PrivacyGateway()
    return _gateway
