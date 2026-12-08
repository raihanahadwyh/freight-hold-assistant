"""Replace detected personal data with vault tokens."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

from backend.privacy.detector import KNOWN, TOKEN_RE, KnownEntityIndex, Span, detect
from backend.privacy.vault import get_vault


@dataclass
class MaskResult:
    text: str
    counts: Counter = field(default_factory=Counter)
    tokens: list[str] = field(default_factory=list)


def mask_text(text: str | None, known: KnownEntityIndex | None = None, *, vault=None, ocr: bool = False) -> MaskResult:
    if not text:
        return MaskResult(text or "")
    vault = vault or get_vault()
    spans: list[Span] = [s for s in detect(text, known or KNOWN, ocr=ocr) if not TOKEN_RE.fullmatch(s.value)]
    out, last = [], 0
    res = MaskResult("")
    for s in spans:
        # Do not split an existing token
        out.append(text[last:s.start])
        tok = vault.token_for(s.kind, s.value)
        out.append(tok)
        res.counts[s.kind] += 1
        res.tokens.append(tok)
        last = s.end
    out.append(text[last:])
    res.text = "".join(out)
    return res


def mask_value(value: str | None, kind: str, *, vault=None) -> str | None:
    """Mask a whole structured field whose meaning is known (e.g. PTYMST.CONTACT -> PERSON)."""
    if value is None or str(value).strip() == "":
        return value
    return (vault or get_vault()).token_for(kind, str(value).strip())
