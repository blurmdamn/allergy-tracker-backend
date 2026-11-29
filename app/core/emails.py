from __future__ import annotations

import asyncio
import logging
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr, parseaddr

import certifi

from app.core.config import settings

logger = logging.getLogger(__name__)

SMTP_TIMEOUT_SECONDS = 20


def _print_to_console(to_email: str, subject: str, html: str, text: str | None) -> None:
    print("\n=== EMAIL (console) ===")
    print("To:", to_email)
    print("Subject:", subject)
    print(text or html)
    print("=======================\n")


def build_message(to_email: str, subject: str, html: str, text: str | None) -> EmailMessage:
    name, address = parseaddr(settings.EMAIL_FROM)
    # Gmail и большинство сервисов разрешают отправлять только от имени своего ящика
    sender = address or settings.SMTP_USERNAME or ""

    message = EmailMessage()
    message["From"] = formataddr((name, sender)) if name else sender
    message["To"] = to_email
    message["Subject"] = subject
    message.set_content(text or "Откройте письмо в программе, которая показывает HTML.")
    message.add_alternative(html, subtype="html")
    return message


def _send_smtp_sync(message: EmailMessage) -> None:
    # сертификаты из certifi: Python с python.org на macOS (и некоторые серверы)
    # не видит системных сертификатов и падает с CERTIFICATE_VERIFY_FAILED
    context = ssl.create_default_context(cafile=certifi.where())

    if settings.SMTP_SSL:
        server = smtplib.SMTP_SSL(settings.SMTP_HOST, settings.SMTP_PORT, timeout=SMTP_TIMEOUT_SECONDS, context=context)
    else:
        server = smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT, timeout=SMTP_TIMEOUT_SECONDS)

    with server:
        if not settings.SMTP_SSL:
            server.starttls(context=context)
        if settings.SMTP_USERNAME:
            server.login(settings.SMTP_USERNAME, settings.SMTP_PASSWORD or "")
        server.send_message(message)


async def send_email(to_email: str, subject: str, html: str, text: str | None = None) -> None:
    """
    Отправка письма. EMAIL_PROVIDER:
    - console: печатает письмо в терминал (разработка)
    - smtp: любой почтовый сервис по SMTP (Gmail, Яндекс, Brevo, Mailgun…)
    Если провайдер не настроен до конца — письмо печатается в терминал.
    """
    provider = (settings.EMAIL_PROVIDER or "console").lower()

    if provider == "smtp" and not settings.SMTP_HOST:
        logger.warning("SMTP_HOST is missing. Falling back to console.")
        provider = "console"

    if provider == "console":
        _print_to_console(to_email, subject, html, text)
        return

    # smtplib синхронный -> отправляем в отдельном потоке, чтобы не блокировать event loop
    if provider == "smtp":
        await asyncio.to_thread(_send_smtp_sync, build_message(to_email, subject, html, text))
        return

    raise ValueError(f"Unknown EMAIL_PROVIDER: {provider}")
