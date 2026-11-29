from __future__ import annotations

import asyncio
import logging

from sendgrid import SendGridAPIClient
from sendgrid.helpers.mail import Mail

from app.core.config import settings

logger = logging.getLogger(__name__)


def _print_to_console(to_email: str, subject: str, html: str, text: str | None) -> None:
    print("\n=== EMAIL (console) ===")
    print("To:", to_email)
    print("Subject:", subject)
    print(text or html)
    print("=======================\n")


async def send_email(to_email: str, subject: str, html: str, text: str | None = None) -> None:
    """
    Унифицированная отправка email.
    - console: печатает письмо в терминал (fallback/dev)
    - sendgrid: отправляет через SendGrid
    """
    provider = (settings.EMAIL_PROVIDER or "console").lower()

    if provider == "sendgrid" and not settings.SENDGRID_API_KEY:
        logger.warning("SENDGRID_API_KEY is missing. Falling back to console.")
        provider = "console"

    if provider == "console":
        _print_to_console(to_email, subject, html, text)
        return

    if provider == "sendgrid":
        message = Mail(
            from_email=settings.EMAIL_FROM,
            to_emails=to_email,
            subject=subject,
            html_content=html,
            plain_text_content=text,
        )

        # sendgrid SDK синхронный -> отправляем в отдельном потоке, чтобы не блокировать event loop
        def _send_sync() -> None:
            SendGridAPIClient(settings.SENDGRID_API_KEY).send(message)

        await asyncio.to_thread(_send_sync)
        return

    raise ValueError(f"Unknown EMAIL_PROVIDER: {provider}")
