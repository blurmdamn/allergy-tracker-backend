import json
from typing import Annotated

from pydantic import field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_ignore_empty=True,
        extra="ignore",
    )
    DATABASE_URL: str


    SECRET_KEY: str
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    REFRESH_TOKEN_EXPIRE_DAYS: int = 30

    # ограничение частоты запросов к /auth (вход, регистрация, сброс пароля)
    RATE_LIMIT_ENABLED: bool = True

# email
    EMAIL_PROVIDER: str = "console"  # console | smtp

    # SMTP: Gmail, Яндекс, Brevo, Mailgun и любой другой почтовый сервис
    SMTP_HOST: str | None = None
    SMTP_PORT: int = 587
    SMTP_USERNAME: str | None = None
    SMTP_PASSWORD: str | None = None
    # 587 — STARTTLS (обычно), 465 — сразу TLS (SMTP_SSL=true)
    SMTP_SSL: bool = False
    EMAIL_FROM: str = "Allergy Tracker <no-reply@example.com>"
    FRONTEND_BASE_URL: str = "http://localhost:5173"


# web push (PWA): ключи генерирует scripts/generate_vapid_keys.py
    VAPID_PUBLIC_KEY: str | None = None
    VAPID_PRIVATE_KEY: str | None = None
    VAPID_SUBJECT: str = "mailto:admin@example.com"

# вход через Google: OAuth Client ID (Web) из Google Cloud Console
    GOOGLE_CLIENT_ID: str | None = None

# telegram
    TELEGRAM_BOT_TOKEN: str | None = None
    TELEGRAM_BOT_USERNAME: str | None = None
    TELEGRAM_ENABLED: bool = False
    TELEGRAM_POLLING_ENABLED: bool = True
    TELEGRAM_POLLING_INTERVAL_SECONDS: int = 5
    TELEGRAM_REMINDER_INTERVAL_SECONDS: int = 60

    # адреса фронтенда через запятую: "https://app.vercel.app,http://localhost:5173"
    # (JSON-список тоже подходит)
    BACKEND_CORS_ORIGINS: Annotated[list[str], NoDecode] = [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ]

    @field_validator("DATABASE_URL")
    @classmethod
    def _use_asyncpg_driver(cls, value: str) -> str:
        # хостинги (Railway, Render, Heroku) выдают postgres:// или postgresql://
        for prefix in ("postgres://", "postgresql://"):
            if value.startswith(prefix):
                return "postgresql+asyncpg://" + value[len(prefix):]
        return value

    @field_validator("BACKEND_CORS_ORIGINS", mode="before")
    @classmethod
    def _split_origins(cls, value):
        if isinstance(value, str):
            value = value.strip()
            if value.startswith("["):
                value = json.loads(value)
            else:
                value = value.split(",")
        # без завершающего "/", иначе браузерный Origin не совпадёт
        return [origin.strip().rstrip("/") for origin in value if origin.strip()]


settings = Settings()
