"""Telegram Bot API adapter. The same code talks to the capstone simulator
(TELEGRAM_API_BASE=http://127.0.0.1:8082) or to api.telegram.org; only settings change.
The bot token is read from the environment and never logged (URLs are redacted)."""
from __future__ import annotations

import httpx

from backend.core.config import get_settings


class TelegramError(Exception):
    def __init__(self, msg, retryable: bool, ambiguous: bool = False, retry_after: float | None = None):
        super().__init__(msg)
        self.retryable, self.ambiguous, self.retry_after = retryable, ambiguous, retry_after


class TelegramClient:
    def __init__(self, base: str | None = None, token: str | None = None, timeout: float = 10.0):
        s = get_settings()
        self.base = (base or s.telegram_api_base).rstrip("/")
        self.token = token or s.telegram_bot_token
        self.timeout = timeout

    def _url(self, method: str) -> str:
        return f"{self.base}/bot{self.token}/{method}"

    def _call(self, method: str, payload: dict | None = None, timeout: float | None = None) -> dict:
        try:
            r = httpx.post(self._url(method), json=payload or {}, timeout=timeout or self.timeout)
        except httpx.ConnectError as e:
            raise TelegramError(f"{method}: connection failed", retryable=True) from None
        except httpx.TimeoutException:
            # the request may have reached Telegram: the outcome is unknown
            raise TelegramError(f"{method}: timeout", retryable=False, ambiguous=True) from None
        if r.status_code == 429:
            ra = (r.json().get("parameters") or {}).get("retry_after", 5) if r.content else 5
            raise TelegramError(f"{method}: rate limited", retryable=True, retry_after=float(ra))
        if r.status_code >= 500:
            raise TelegramError(f"{method}: server error {r.status_code}", retryable=True)
        data = r.json()
        if not data.get("ok"):
            raise TelegramError(f"{method}: {data.get('description', 'error')}", retryable=False)
        return data["result"]

    def get_me(self) -> dict:
        return self._call("getMe")

    def get_updates(self, offset: int | None = None, timeout: int = 0) -> list[dict]:
        payload = {"timeout": timeout, "allowed_updates": ["message"]}
        if offset is not None:
            payload["offset"] = offset
        return self._call("getUpdates", payload, timeout=self.timeout + timeout)

    def send_message(self, chat_id: int | str, text: str) -> dict:
        return self._call("sendMessage", {"chat_id": chat_id, "text": text[:4096],
                                          "disable_web_page_preview": True})

    def set_webhook(self, url: str, secret: str) -> dict:
        return self._call("setWebhook", {"url": url, "secret_token": secret, "allowed_updates": ["message"]})

    def delete_webhook(self) -> dict:
        return self._call("deleteWebhook")

    def webhook_info(self) -> dict:
        return self._call("getWebhookInfo")
