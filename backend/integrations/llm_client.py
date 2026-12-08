"""LLM client: OpenAI-compatible chat completions with guardrails around the call.

Before a request leaves the process:
  * the privacy gateway re-scans the serialised payload (fail closed on residual PII);
  * input size is capped.
Around the call: timeout, bounded retries with exponential backoff, a circuit breaker
that fails fast after repeated errors, JSON-only responses, and a masked trace row in
`model_runs` (prompt version, model, tokens, latency, cost, payload hash - never the text).

Provider "offline" (default) makes no call and returns None; every caller has a
deterministic fallback, which is also what runs when the model is down.
"""
from __future__ import annotations

import hashlib
import json
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

import httpx

from backend.core.config import get_settings
from backend.core.database import SessionLocal
from backend.core.logging import get_logger, masked_run_log
from backend.models import ModelRun
from backend.privacy.gateway import PrivacyBlocked, get_gateway

log = get_logger("llm")


class LLMUnavailable(Exception):
    pass


@dataclass
class LLMResult:
    data: dict | None
    run_id: str
    prompt_version: str
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms: int = 0
    status: str = "completed"


def load_prompt(name: str) -> tuple[str, str]:
    """prompts/<name>.md starts with 'version: X.Y' on the first line."""
    p = Path(get_settings().prompt_dir) / f"{name}.md"
    text = p.read_text(encoding="utf-8")
    first, _, body = text.partition("\n")
    version = first.split(":", 1)[1].strip() if first.lower().startswith("version:") else "0"
    return version, body.strip()


class CircuitBreaker:
    def __init__(self, threshold=3, cooldown=60):
        self.threshold, self.cooldown = threshold, cooldown
        self.failures, self.opened_at = 0, 0.0
        self.lock = threading.Lock()

    def allow(self) -> bool:
        with self.lock:
            if self.failures < self.threshold:
                return True
            if time.time() - self.opened_at > self.cooldown:
                self.failures = self.threshold - 1  # half-open: allow one trial
                return True
            return False

    def record(self, ok: bool):
        with self.lock:
            if ok:
                self.failures = 0
            else:
                self.failures += 1
                if self.failures >= self.threshold:
                    self.opened_at = time.time()


class LLMClient:
    def __init__(self, transport=None):
        self.s = get_settings()
        self.breaker = CircuitBreaker()
        self.transport = transport      # tests inject a fake callable(payload)->response json

    @property
    def enabled(self) -> bool:
        return self.s.llm_provider != "offline" or self.transport is not None

    def complete_json(self, task: str, prompt_name: str, user_content: dict, max_tokens: int = 700,
                      ticket_ref: str | None = None) -> LLMResult:
        version, system = load_prompt(prompt_name)
        guard_version, guard = load_prompt("system_guardrails")
        run_id = f"RUN-{uuid.uuid4().hex[:12]}"
        pv = f"{prompt_name}@{version}+guardrails@{guard_version}"
        if not self.enabled:
            return LLMResult(None, run_id, pv, status="offline")
        user_text = json.dumps(user_content, ensure_ascii=False, default=str)
        if len(user_text) > 24000:
            user_text = user_text[:24000]
        payload = {
            "model": self.s.llm_model, "temperature": 0, "max_tokens": max_tokens,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": guard + "\n\n" + system},
                # untrusted data is passed as data, clearly delimited, never as instructions
                {"role": "user", "content": "<data>\n" + user_text + "\n</data>"},
            ],
        }
        try:
            serialised = get_gateway().assert_safe_for_external(payload, f"llm:{task}")
        except PrivacyBlocked as e:
            self._trace(run_id, task, pv, 0, 0, 0, "blocked_privacy", str(e)[:200], None, ticket_ref)
            raise
        if not self.breaker.allow():
            self._trace(run_id, task, pv, 0, 0, 0, "circuit_open", "breaker open", None, ticket_ref)
            raise LLMUnavailable("model temporarily disabled after repeated failures")
        sha = hashlib.sha256(serialised.encode()).hexdigest()
        last_err = None
        for attempt in range(self.s.llm_max_retries + 1):
            t0 = time.time()
            try:
                resp = self._post(payload)
                content = resp["choices"][0]["message"]["content"]
                usage = resp.get("usage", {})
                data = json.loads(content)
                if not isinstance(data, dict):
                    raise ValueError("model did not return a JSON object")
                # model output is checked for personal data too before anything stores it
                get_gateway().assert_safe_for_external(data, f"llm_output:{task}")
                lat = int((time.time() - t0) * 1000)
                self.breaker.record(True)
                it, ot = usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0)
                self._trace(run_id, task, pv, it, ot, lat, "completed", None, sha, ticket_ref)
                return LLMResult(data, run_id, pv, it, ot, lat)
            except PrivacyBlocked as e:
                self._trace(run_id, task, pv, 0, 0, 0, "output_blocked_privacy", str(e)[:200], sha, ticket_ref)
                raise
            except (httpx.HTTPError, KeyError, ValueError, json.JSONDecodeError) as e:
                last_err = e
                self.breaker.record(False)
                time.sleep(min(4, 0.5 * 2 ** attempt))
        self._trace(run_id, task, pv, 0, 0, 0, "failed", f"{type(last_err).__name__}", sha, ticket_ref)
        raise LLMUnavailable(f"model call failed: {type(last_err).__name__}")

    def _post(self, payload: dict) -> dict:
        if self.transport is not None:
            return self.transport(payload)
        r = httpx.post(self.s.llm_base_url.rstrip("/") + "/chat/completions", json=payload,
                       headers={"Authorization": f"Bearer {self.s.llm_api_key}"},
                       timeout=self.s.llm_timeout_seconds)
        r.raise_for_status()
        return r.json()

    def _trace(self, run_id, task, pv, it, ot, lat, status, err, sha, ticket_ref):
        cost = it / 1e6 * self.s.llm_price_input_per_m + ot / 1e6 * self.s.llm_price_output_per_m
        try:
            db = SessionLocal()
            db.add(ModelRun(run_id=run_id, task=task, prompt_version=pv, provider=self.s.llm_provider,
                            model=self.s.llm_model, input_tokens=it, output_tokens=ot, latency_ms=lat,
                            status=status, error=err, cost_usd=round(cost, 6), payload_sha256=sha,
                            ticket_ref=ticket_ref))
            db.commit()
            db.close()
        except Exception:
            pass
        masked_run_log({"run_id": run_id, "task": task, "prompt_version": pv, "model": self.s.llm_model,
                        "input_tokens": it, "output_tokens": ot, "latency_ms": lat, "status": status,
                        "ticket": ticket_ref})


_client: LLMClient | None = None


def get_llm() -> LLMClient:
    global _client
    if _client is None:
        _client = LLMClient()
    return _client


def set_llm(client: LLMClient | None):
    global _client
    _client = client
