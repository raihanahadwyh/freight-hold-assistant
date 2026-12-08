"""SMTP client for review reminders (capstone test mailbox: 127.0.0.1:1026, no auth)."""
from __future__ import annotations

import smtplib
from email.message import EmailMessage

from backend.core.config import get_settings


def send_email(to: list[str], subject: str, body: str) -> None:
    s = get_settings()
    msg = EmailMessage()
    msg["From"] = s.smtp_from
    msg["To"] = ", ".join(to)
    msg["Subject"] = subject
    msg.set_content(body)
    with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=10) as smtp:
        if s.smtp_use_tls:
            smtp.starttls()
        if s.smtp_username:
            smtp.login(s.smtp_username, s.smtp_password)
        smtp.send_message(msg)
