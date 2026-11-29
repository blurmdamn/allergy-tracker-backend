from unittest.mock import MagicMock, patch

import pytest

from app.core import emails
from app.core.config import settings


@pytest.fixture
def smtp_settings(monkeypatch):
    monkeypatch.setattr(settings, "EMAIL_PROVIDER", "smtp")
    monkeypatch.setattr(settings, "SMTP_HOST", "smtp.gmail.com")
    monkeypatch.setattr(settings, "SMTP_PORT", 587)
    monkeypatch.setattr(settings, "SMTP_USERNAME", "tracker@gmail.com")
    monkeypatch.setattr(settings, "SMTP_PASSWORD", "app-password")
    monkeypatch.setattr(settings, "SMTP_SSL", False)
    monkeypatch.setattr(settings, "EMAIL_FROM", "Allergy Tracker <tracker@gmail.com>")


async def test_smtp_starttls_login_and_message(smtp_settings):
    server = MagicMock()
    with patch("app.core.emails.smtplib.SMTP", return_value=server) as smtp_cls:
        await emails.send_email("user@example.com", "Сброс пароля", "<p>Ссылка</p>", text="Ссылка")

    smtp_cls.assert_called_once()
    assert smtp_cls.call_args.args[:2] == ("smtp.gmail.com", 587)
    inner = server
    inner.starttls.assert_called_once()
    inner.login.assert_called_once_with("tracker@gmail.com", "app-password")

    message = inner.send_message.call_args.args[0]
    assert message["To"] == "user@example.com"
    assert message["Subject"] == "Сброс пароля"
    assert "tracker@gmail.com" in message["From"]
    parts = {part.get_content_type() for part in message.iter_parts()}
    assert parts == {"text/plain", "text/html"}


async def test_smtp_ssl_port(smtp_settings, monkeypatch):
    monkeypatch.setattr(settings, "SMTP_SSL", True)
    monkeypatch.setattr(settings, "SMTP_PORT", 465)
    server = MagicMock()
    with patch("app.core.emails.smtplib.SMTP_SSL", return_value=server) as ssl_cls:
        await emails.send_email("user@example.com", "s", "<p>h</p>")
    assert ssl_cls.call_args.args[:2] == ("smtp.gmail.com", 465)
    server.starttls.assert_not_called()


async def test_missing_smtp_host_falls_back_to_console(monkeypatch, capsys):
    monkeypatch.setattr(settings, "EMAIL_PROVIDER", "smtp")
    monkeypatch.setattr(settings, "SMTP_HOST", None)
    await emails.send_email("user@example.com", "Subject", "<p>h</p>", text="plain body")
    assert "plain body" in capsys.readouterr().out
