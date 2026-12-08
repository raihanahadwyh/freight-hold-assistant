import hmac

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from sqlalchemy.orm import Session

from backend.core.config import get_settings
from backend.core.database import get_db
from backend.core.dependencies import limiter, require
from backend.integrations.telegram_client import TelegramClient, TelegramError
from backend.models import User
from backend.services import ticket_service

router = APIRouter(prefix="/telegram", tags=["telegram"])


@router.post("/webhook")
async def webhook(request: Request, db: Session = Depends(get_db),
                  x_telegram_bot_api_secret_token: str | None = Header(default=None)):
    secret = get_settings().telegram_webhook_secret
    if not secret or not x_telegram_bot_api_secret_token or not hmac.compare_digest(secret, x_telegram_bot_api_secret_token):
        raise HTTPException(401, "invalid webhook secret")
    if not limiter.check("telegram:webhook", 600):
        raise HTTPException(429, "rate limit")
    body = await request.body()
    if len(body) > 64 * 1024:
        raise HTTPException(413, "update too large")
    try:
        update = await request.json()
        ticket_service.intake_update(db, update)
    except ValueError:
        return {"ok": True, "ignored": True}   # acknowledge unsupported updates so Telegram does not retry forever
    return {"ok": True}


@router.get("/health")
def health(user: User = Depends(require("dashboard.view"))):
    try:
        me = TelegramClient(timeout=3).get_me()
        return {"ok": True, "mode": get_settings().telegram_mode, "bot": me.get("username")}
    except TelegramError as e:
        return {"ok": False, "mode": get_settings().telegram_mode, "error": str(e)}
