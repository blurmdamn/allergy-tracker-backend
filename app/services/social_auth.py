"""
Проверка входа через Telegram Login Widget и Google Identity Services.

Сервер ничему из браузера не верит на слово:
- данные Telegram подписаны HMAC от токена бота;
- Google ID token — JWT, подписанный ключами Google (RS256).
"""
from __future__ import annotations

import hashlib
import hmac
import time
from dataclasses import dataclass
from typing import Any

import httpx
from jose import JWTError, jwt

from app.core.config import settings

# данные виджета Telegram действительны сутки
TELEGRAM_AUTH_MAX_AGE_SECONDS = 24 * 60 * 60
TELEGRAM_SIGNED_FIELDS = ("id", "first_name", "last_name", "username", "photo_url", "auth_date")

GOOGLE_JWKS_URL = "https://www.googleapis.com/oauth2/v3/certs"
GOOGLE_ISSUERS = ("accounts.google.com", "https://accounts.google.com")
GOOGLE_JWKS_CACHE_SECONDS = 60 * 60

_google_jwks_cache: dict[str, Any] = {"keys": None, "fetched_at": 0.0}


class SocialAuthError(Exception):
    pass


@dataclass
class TelegramIdentity:
    telegram_id: int
    username: str | None
    first_name: str | None


@dataclass
class GoogleIdentity:
    sub: str
    email: str
    name: str | None


def is_telegram_login_configured() -> bool:
    return bool(settings.TELEGRAM_BOT_TOKEN and settings.TELEGRAM_BOT_USERNAME)


def telegram_bot_id() -> int | None:
    """Id бота — часть токена до ":"; публичный (это id пользователя-бота)."""
    raw = (settings.TELEGRAM_BOT_TOKEN or "").split(":", 1)[0]
    return int(raw) if raw.isdigit() else None


def is_google_login_configured() -> bool:
    return bool(settings.GOOGLE_CLIENT_ID)


def verify_telegram_login(data: dict[str, Any], now: float | None = None) -> TelegramIdentity:
    """https://core.telegram.org/widgets/login#checking-authorization"""
    if not is_telegram_login_configured():
        raise SocialAuthError("Telegram login is not configured")

    received_hash = str(data.get("hash") or "")
    check_string = "\n".join(
        f"{key}={data[key]}"
        for key in sorted(TELEGRAM_SIGNED_FIELDS)
        if data.get(key) is not None
    )
    secret = hashlib.sha256(settings.TELEGRAM_BOT_TOKEN.encode()).digest()
    expected = hmac.new(secret, check_string.encode(), hashlib.sha256).hexdigest()

    if not received_hash or not hmac.compare_digest(expected, received_hash):
        raise SocialAuthError("Invalid Telegram signature")

    try:
        auth_date = int(data["auth_date"])
        telegram_id = int(data["id"])
    except (KeyError, TypeError, ValueError) as exc:
        raise SocialAuthError("Invalid Telegram data") from exc

    if (now or time.time()) - auth_date > TELEGRAM_AUTH_MAX_AGE_SECONDS:
        raise SocialAuthError("Telegram login data has expired")

    return TelegramIdentity(
        telegram_id=telegram_id,
        username=data.get("username"),
        first_name=data.get("first_name"),
    )


async def _get_google_jwks() -> dict[str, Any]:
    now = time.time()
    cached = _google_jwks_cache["keys"]
    if cached and now - _google_jwks_cache["fetched_at"] < GOOGLE_JWKS_CACHE_SECONDS:
        return cached

    async with httpx.AsyncClient(timeout=10) as client:
        response = await client.get(GOOGLE_JWKS_URL)
        response.raise_for_status()
        keys = response.json()

    _google_jwks_cache.update(keys=keys, fetched_at=now)
    return keys


async def verify_google_credential(credential: str) -> GoogleIdentity:
    if not is_google_login_configured():
        raise SocialAuthError("Google login is not configured")

    try:
        jwks = await _get_google_jwks()
    except httpx.HTTPError as exc:
        raise SocialAuthError("Could not fetch Google keys") from exc

    try:
        claims = jwt.decode(
            credential,
            jwks,
            algorithms=["RS256"],
            audience=settings.GOOGLE_CLIENT_ID,
            options={"verify_at_hash": False},
        )
    except JWTError as exc:
        raise SocialAuthError("Invalid Google credential") from exc

    if claims.get("iss") not in GOOGLE_ISSUERS:
        raise SocialAuthError("Invalid Google credential issuer")

    # аккаунт по email привязываем только если Google подтвердил адрес
    if not claims.get("email") or claims.get("email_verified") is not True:
        raise SocialAuthError("Google account email is not verified")

    return GoogleIdentity(
        sub=str(claims["sub"]),
        email=str(claims["email"]).strip().lower(),
        name=claims.get("name"),
    )
