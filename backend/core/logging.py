"""Structured logging with a last-line privacy filter.

Every log record passes through `PrivacyLogFilter`, which runs the text detector and
replaces anything that looks like personal data. Callers should already log only
tokens/IDs; this filter is defence in depth and is covered by the leak test.
"""
from __future__ import annotations

import json
import logging
import sys
from datetime import datetime, timezone
from pathlib import Path

from backend.core.config import ROOT_DIR, get_settings


class PrivacyLogFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        from backend.privacy.detector import redact_for_log

        try:
            msg = record.getMessage()
        except Exception:
            msg = str(record.msg)
        record.msg = redact_for_log(msg)
        record.args = ()
        return True


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        extra = getattr(record, "extra_fields", None)
        if isinstance(extra, dict):
            payload.update(extra)
        return json.dumps(payload, ensure_ascii=False, default=str)


_configured = False


def configure_logging() -> None:
    global _configured
    if _configured:
        return
    s = get_settings()
    root = logging.getLogger("fha")
    root.setLevel(s.log_level)
    root.propagate = False
    fmt = JsonFormatter()
    flt = PrivacyLogFilter()
    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)
    sh.addFilter(flt)
    root.addHandler(sh)
    logdir = ROOT_DIR / "logs"
    logdir.mkdir(exist_ok=True)
    fh = logging.FileHandler(logdir / "app.jsonl", encoding="utf-8")
    fh.setFormatter(fmt)
    fh.addFilter(flt)
    root.addHandler(fh)
    _configured = True


def get_logger(name: str) -> logging.Logger:
    configure_logging()
    return logging.getLogger(f"fha.{name}")


def masked_run_log(event: dict, path: Path | None = None) -> None:
    """Append a masked, publishable run-log line (logs/masked_run_log.jsonl)."""
    from backend.privacy.detector import redact_for_log

    path = path or (ROOT_DIR / "logs" / "masked_run_log.jsonl")
    line = redact_for_log(json.dumps(event, ensure_ascii=False, default=str))
    with open(path, "a", encoding="utf-8") as f:
        f.write(line + "\n")
