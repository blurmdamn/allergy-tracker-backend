"""Поиск или создание аккаунта по проверенной личности Telegram/Google."""
from __future__ import annotations

import logging
from datetime import datetime, timezone as dt_timezone

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.timezones import DEFAULT_TIMEZONE
from app.models.telegram import TelegramAccount
from app.models.users import User
from app.services.auto_reminders import ensure_daily_checkin_reminder
from app.services.bot_texts import normalize_language
from app.services.social_auth import GoogleIdentity, TelegramIdentity
from app.services.telegram_service import generate_link_token, send_start_success_message

logger = logging.getLogger(__name__)


def _utcnow() -> datetime:
    return datetime.now(dt_timezone.utc).replace(tzinfo=None)


def _new_user(*, email: str | None, timezone: str | None, language: str | None) -> User:
    return User(
        email=email,
        password_hash=None,
        role="patient",
        is_active=True,
        timezone=timezone or DEFAULT_TIMEZONE,
        language=normalize_language(language),
    )


async def login_with_telegram(
    db: AsyncSession,
    identity: TelegramIdentity,
    *,
    timezone: str | None = None,
    language: str | None = None,
) -> tuple[User, bool]:
    """
    Для личного чата chat_id == id пользователя Telegram, поэтому вход
    находит аккаунт, к которому этот Telegram уже привязан.
    """
    res = await db.execute(
        select(TelegramAccount).where(
            TelegramAccount.chat_id == identity.telegram_id,
            TelegramAccount.is_active.is_(True),
        )
    )
    account = res.scalar_one_or_none()

    if account is not None:
        user = await db.get(User, account.user_id)
        account.username = identity.username
        account.first_name = identity.first_name
        await db.commit()
        return user, False

    user = _new_user(email=None, timezone=timezone, language=language)
    db.add(user)
    await db.flush()

    db.add(
        TelegramAccount(
            user_id=user.id,
            chat_id=identity.telegram_id,
            username=identity.username,
            first_name=identity.first_name,
            language_code=language,
            link_token=generate_link_token(),
            linked_at=_utcnow(),
            is_active=True,
        )
    )
    checkin_reminder = await ensure_daily_checkin_reminder(db, user.id)
    await db.commit()
    await db.refresh(user)

    # приветствие в боте; если пользователь не разрешил боту писать — просто не дойдёт
    try:
        await send_start_success_message(
            identity.telegram_id,
            checkin_reminder_time=checkin_reminder.scheduled_at.strftime("%H:%M") if checkin_reminder else None,
            lang=user.language,
        )
    except Exception:
        logger.warning("Could not send Telegram welcome message to a new user")

    return user, True


async def login_with_google(
    db: AsyncSession,
    identity: GoogleIdentity,
    *,
    timezone: str | None = None,
    language: str | None = None,
) -> tuple[User, bool]:
    res = await db.execute(select(User).where(User.google_sub == identity.sub))
    user = res.scalar_one_or_none()
    if user is not None:
        return user, False

    # аккаунт с тем же email (зарегистрирован паролем) — связываем:
    # Google подтвердил, что адрес принадлежит этому человеку
    res = await db.execute(select(User).where(func.lower(User.email) == identity.email))
    user = res.scalars().first()
    if user is not None:
        user.google_sub = identity.sub
        await db.commit()
        return user, False

    user = _new_user(email=identity.email, timezone=timezone, language=language)
    user.google_sub = identity.sub
    db.add(user)
    await db.commit()
    await db.refresh(user)
    return user, True
