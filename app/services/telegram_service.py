from __future__ import annotations

import logging
from datetime import datetime, timezone
from secrets import token_urlsafe
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.telegram import TelegramAccount
from app.models.users import User
from app.services.auto_reminders import ensure_daily_checkin_reminder
from app.services.bot_texts import (
    DEFAULT_LANGUAGE,
    LANGUAGE_NAMES,
    SUPPORTED_LANGUAGES,
    normalize_language,
    t,
)

logger = logging.getLogger(__name__)

# Long polling: Telegram держит запрос открытым до N секунд, пока не появятся апдейты.
TELEGRAM_LONG_POLL_TIMEOUT_SECONDS = 25


def is_telegram_configured() -> bool:
    return bool(settings.TELEGRAM_ENABLED and settings.TELEGRAM_BOT_TOKEN)


def get_bot_username() -> str | None:
    if not settings.TELEGRAM_BOT_USERNAME:
        return None

    return settings.TELEGRAM_BOT_USERNAME.removeprefix("@")


def build_telegram_url(link_token: str) -> str | None:
    username = get_bot_username()

    if not username:
        return None

    return f"https://t.me/{username}?start={link_token}"


def is_public_frontend_url() -> bool:
    """
    Telegram не принимает localhost / 127.0.0.1 в URL-кнопках inline keyboard.
    Поэтому кнопки с url добавляем только для публичного https frontend.
    """
    base_url = settings.FRONTEND_BASE_URL.lower().strip()

    local_markers = [
        "localhost",
        "127.0.0.1",
        "0.0.0.0",
    ]

    return base_url.startswith("https://") and not any(
        marker in base_url for marker in local_markers
    )


def build_frontend_url(path: str = "/") -> str | None:
    if not is_public_frontend_url():
        return None

    base_url = settings.FRONTEND_BASE_URL.rstrip("/")
    normalized_path = path if path.startswith("/") else f"/{path}"

    return f"{base_url}{normalized_path}"


def generate_link_token() -> str:
    return token_urlsafe(24)


def build_inline_keyboard(buttons: list[list[dict[str, str]]]) -> dict[str, Any]:
    return {
        "inline_keyboard": buttons,
    }


CALLBACK_HELP = "help_reminders"
CALLBACK_UNLINK_INFO = "unlink_info"
CALLBACK_CHOOSE_LANGUAGE = "choose_lang"
CALLBACK_SET_LANGUAGE_PREFIX = "lang:"


def main_menu_keyboard(lang: str | None = None) -> dict[str, Any]:
    buttons: list[list[dict[str, str]]] = []

    app_url = build_frontend_url("/")
    if app_url:
        buttons.append([{"text": t(lang, "btn_open_app"), "url": app_url}])

    buttons.append([{"text": t(lang, "btn_what_get"), "callback_data": CALLBACK_HELP}])
    buttons.append([{"text": t(lang, "btn_how_unlink"), "callback_data": CALLBACK_UNLINK_INFO}])
    buttons.append([{"text": t(lang, "btn_language"), "callback_data": CALLBACK_CHOOSE_LANGUAGE}])

    return build_inline_keyboard(buttons)


def language_keyboard() -> dict[str, Any]:
    return build_inline_keyboard(
        [
            [
                {"text": LANGUAGE_NAMES[code], "callback_data": f"{CALLBACK_SET_LANGUAGE_PREFIX}{code}"}
                for code in SUPPORTED_LANGUAGES
            ]
        ]
    )


REMINDER_PRIMARY_LINKS = {
    "daily_checkin": ("btn_open_diary", "/daily-checkin"),
    "medication": ("btn_my_meds", "/medications"),
    "asit_visit": ("btn_asit", "/asit"),
    "questionnaire": ("btn_monitoring", "/daily-checkin"),
}

# callback_data кнопок под напоминаниями: "<action>:<reminder_id>"
CALLBACK_MEDICATION_TAKEN = "med_taken"
CALLBACK_SNOOZE = "snooze"


def build_reminder_callback(action: str, reminder_id: int) -> str:
    return f"{action}:{reminder_id}"


def parse_reminder_callback(data: str | None) -> tuple[str, int] | None:
    if not data or ":" not in data:
        return None
    action, _, raw_id = data.partition(":")
    if action not in (CALLBACK_MEDICATION_TAKEN, CALLBACK_SNOOZE) or not raw_id.isdigit():
        return None
    return action, int(raw_id)


def reminder_keyboard(
    reminder_type: str,
    reminder_id: int | None = None,
    *,
    include_actions: bool = True,
    lang: str | None = None,
) -> dict[str, Any] | None:
    buttons: list[list[dict[str, str]]] = []

    if include_actions and reminder_id is not None:
        actions: list[dict[str, str]] = []
        if reminder_type == "medication":
            actions.append(
                {
                    "text": t(lang, "btn_taken"),
                    "callback_data": build_reminder_callback(CALLBACK_MEDICATION_TAKEN, reminder_id),
                }
            )
        actions.append(
            {
                "text": t(lang, "btn_snooze"),
                "callback_data": build_reminder_callback(CALLBACK_SNOOZE, reminder_id),
            }
        )
        buttons.append(actions)

    primary_key, primary_path = REMINDER_PRIMARY_LINKS.get(reminder_type, ("btn_open_app", "/"))
    primary_url = build_frontend_url(primary_path)

    if primary_url:
        buttons.append([{"text": t(lang, primary_key), "url": primary_url}])

    statistics_url = build_frontend_url("/results")

    if statistics_url:
        buttons.append([{"text": t(lang, "btn_stats"), "url": statistics_url}])

    return build_inline_keyboard(buttons) if buttons else None


async def get_or_create_telegram_account(
    db: AsyncSession,
    user_id: int,
) -> TelegramAccount:
    res = await db.execute(
        select(TelegramAccount).where(TelegramAccount.user_id == user_id)
    )
    account = res.scalar_one_or_none()

    if account:
        return account

    account = TelegramAccount(
        user_id=user_id,
        link_token=generate_link_token(),
        is_active=True,
    )
    db.add(account)
    await db.commit()
    await db.refresh(account)

    return account


def _clear_telegram_link(account: TelegramAccount) -> None:
    account.chat_id = None
    account.username = None
    account.first_name = None
    account.linked_at = None


async def refresh_telegram_link_token(
    db: AsyncSession,
    user_id: int,
) -> TelegramAccount:
    account = await get_or_create_telegram_account(db=db, user_id=user_id)

    account.link_token = generate_link_token()
    _clear_telegram_link(account)
    account.is_active = True

    await db.commit()
    await db.refresh(account)

    return account


async def unlink_telegram_account(
    db: AsyncSession,
    user_id: int,
) -> TelegramAccount | None:
    res = await db.execute(
        select(TelegramAccount).where(TelegramAccount.user_id == user_id)
    )
    account = res.scalar_one_or_none()

    if not account:
        return None

    _clear_telegram_link(account)
    account.is_active = False
    # старая ссылка/QR-код больше не должна привязывать чат
    account.link_token = generate_link_token()

    await db.commit()
    await db.refresh(account)

    return account


async def _call_telegram_api(
    method: str,
    payload: dict[str, Any],
    *,
    timeout: float = 15,
) -> Any | None:
    """
    Вызов Bot API. Возвращает поле result или None при ошибке.
    Ошибки логируются без URL: в нём содержится токен бота.
    """
    if not is_telegram_configured():
        return None

    url = f"https://api.telegram.org/bot{settings.TELEGRAM_BOT_TOKEN}/{method}"

    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.post(url, json=payload)
    except httpx.HTTPError as exc:
        logger.warning("Telegram %s request failed: %s", method, type(exc).__name__)
        return None

    try:
        data = response.json()
    except ValueError:
        data = {}

    if response.status_code != 200 or not data.get("ok"):
        logger.warning(
            "Telegram %s failed: %s %s",
            method,
            response.status_code,
            data.get("description") or response.text[:200],
        )
        return None

    return data.get("result")


async def send_telegram_message(
    chat_id: int,
    text: str,
    reply_markup: dict[str, Any] | None = None,
) -> bool:
    payload: dict[str, Any] = {
        "chat_id": chat_id,
        "text": text,
        "disable_web_page_preview": True,
    }

    if reply_markup:
        payload["reply_markup"] = reply_markup

    return await _call_telegram_api("sendMessage", payload) is not None


async def edit_message_reply_markup(
    chat_id: int,
    message_id: int,
    reply_markup: dict[str, Any] | None,
) -> None:
    await _call_telegram_api(
        "editMessageReplyMarkup",
        {
            "chat_id": chat_id,
            "message_id": message_id,
            "reply_markup": reply_markup or {"inline_keyboard": []},
        },
        timeout=10,
    )


async def answer_callback_query(
    callback_query_id: str,
    text: str | None = None,
) -> None:
    payload: dict[str, Any] = {
        "callback_query_id": callback_query_id,
    }

    if text:
        payload["text"] = text

    await _call_telegram_api("answerCallbackQuery", payload, timeout=10)


async def send_start_success_message(
    chat_id: int,
    checkin_reminder_time: str | None = None,
    lang: str | None = None,
) -> None:
    text = t(lang, "start_success")
    if checkin_reminder_time:
        text += t(lang, "start_checkin_reminder", time=checkin_reminder_time)
    text += t(lang, "start_settings_hint")

    await send_telegram_message(chat_id=chat_id, text=text, reply_markup=main_menu_keyboard(lang))


async def send_start_failed_message(chat_id: int, lang: str | None = None) -> None:
    await send_telegram_message(chat_id=chat_id, text=t(lang, "start_failed"))


async def send_help_message(chat_id: int, lang: str | None = None) -> None:
    await send_telegram_message(chat_id=chat_id, text=t(lang, "help"), reply_markup=main_menu_keyboard(lang))


async def send_unlink_info_message(chat_id: int, lang: str | None = None) -> None:
    await send_telegram_message(
        chat_id=chat_id,
        text=t(lang, "unlink_info"),
        reply_markup=main_menu_keyboard(lang),
    )


async def get_linked_user(db: AsyncSession, chat_id: int) -> User | None:
    res = await db.execute(
        select(User)
        .join(TelegramAccount, TelegramAccount.user_id == User.id)
        .where(TelegramAccount.chat_id == chat_id, TelegramAccount.is_active.is_(True))
    )
    return res.scalars().first()


async def resolve_chat_language(db: AsyncSession, chat_id: int, telegram_language: str | None) -> str:
    """Язык привязанного пользователя, иначе — язык интерфейса Telegram."""
    user = await get_linked_user(db, chat_id)
    return normalize_language(user.language if user else telegram_language)


async def get_telegram_updates(
    offset: int | None = None,
    long_poll_timeout: int = TELEGRAM_LONG_POLL_TIMEOUT_SECONDS,
) -> list[dict[str, Any]] | None:
    """Список апдейтов; None — если запрос не удался (стоит подождать перед повтором)."""
    payload: dict[str, Any] = {
        "timeout": long_poll_timeout,
        "allowed_updates": ["message", "callback_query"],
    }

    if offset is not None:
        payload["offset"] = offset

    result = await _call_telegram_api(
        "getUpdates",
        payload,
        timeout=long_poll_timeout + 10,
    )

    if result is None:
        return None

    return list(result)


def extract_start_token(message_text: str | None) -> str | None:
    if not message_text:
        return None

    parts = message_text.strip().split(maxsplit=1)

    if not parts:
        return None

    command = parts[0].split("@", maxsplit=1)[0]

    if command != "/start":
        return None

    if len(parts) < 2:
        return None

    return parts[1].strip() or None


async def process_telegram_start_message(
    db: AsyncSession,
    *,
    chat_id: int,
    token: str,
    username: str | None,
    first_name: str | None,
    language_code: str | None = None,
) -> bool:
    res = await db.execute(
        select(TelegramAccount).where(TelegramAccount.link_token == token)
    )
    account = res.scalar_one_or_none()

    if not account:
        await send_start_failed_message(chat_id, lang=normalize_language(language_code))
        return False

    # chat_id уникален: если этот чат уже привязан к другому аккаунту,
    # отвязываем его там — владелец чата сам выбрал новый аккаунт.
    previous_res = await db.execute(
        select(TelegramAccount).where(
            TelegramAccount.chat_id == chat_id,
            TelegramAccount.id != account.id,
        )
    )
    for previous in previous_res.scalars().all():
        _clear_telegram_link(previous)
        previous.is_active = False
    await db.flush()

    account.chat_id = chat_id
    account.username = username
    account.first_name = first_name
    account.language_code = language_code
    account.linked_at = datetime.now(timezone.utc).replace(tzinfo=None)
    account.is_active = True
    # Ссылка одноразовая: иначе любой, кто увидел QR-код/ссылку,
    # смог бы позже перепривязать напоминания к своему чату.
    account.link_token = generate_link_token()

    checkin_reminder = await ensure_daily_checkin_reminder(db, account.user_id)
    user = await db.get(User, account.user_id)
    lang = user.language if user else None

    await db.commit()

    await send_start_success_message(
        chat_id,
        checkin_reminder_time=checkin_reminder.scheduled_at.strftime("%H:%M") if checkin_reminder else None,
        lang=lang,
    )

    return True


async def process_callback_query(db: AsyncSession, callback_query: dict[str, Any]) -> None:
    callback_query_id = callback_query.get("id")
    data = callback_query.get("data") or ""

    message = callback_query.get("message") or {}
    chat_id = (message.get("chat") or {}).get("id")
    telegram_language = (callback_query.get("from") or {}).get("language_code")

    if not chat_id:
        if callback_query_id:
            await answer_callback_query(callback_query_id)
        return

    chat_id = int(chat_id)

    if data.startswith(CALLBACK_SET_LANGUAGE_PREFIX):
        text = await set_chat_language(db, chat_id, data.removeprefix(CALLBACK_SET_LANGUAGE_PREFIX))
        if callback_query_id:
            await answer_callback_query(callback_query_id, text=text)
        if message.get("message_id"):
            lang = await resolve_chat_language(db, chat_id, telegram_language)
            await send_help_message(chat_id=chat_id, lang=lang)
        return

    if callback_query_id:
        await answer_callback_query(callback_query_id)

    lang = await resolve_chat_language(db, chat_id, telegram_language)

    if data == CALLBACK_HELP:
        await send_help_message(chat_id=chat_id, lang=lang)
    elif data == CALLBACK_UNLINK_INFO:
        await send_unlink_info_message(chat_id=chat_id, lang=lang)
    elif data == CALLBACK_CHOOSE_LANGUAGE:
        await send_telegram_message(
            chat_id=chat_id,
            text=t(lang, "choose_language"),
            reply_markup=language_keyboard(),
        )


async def set_chat_language(db: AsyncSession, chat_id: int, code: str) -> str:
    """Меняет язык бота привязанному пользователю; возвращает текст подтверждения."""
    if code not in SUPPORTED_LANGUAGES:
        code = DEFAULT_LANGUAGE

    user = await get_linked_user(db, chat_id)
    if user is None:
        return t(code, "language_not_linked")

    user.language = code
    await db.commit()
    return t(code, "language_changed")


def extract_command(message_text: str | None) -> str | None:
    """'/help@my_bot' -> 'help'; не команда -> None."""
    if not message_text or not message_text.startswith("/"):
        return None
    return message_text.strip().split(maxsplit=1)[0].split("@", 1)[0][1:].lower() or None


async def process_command(
    db: AsyncSession,
    *,
    chat_id: int,
    command: str,
    telegram_language: str | None,
) -> None:
    """Команды без токена: /start, /help, /language."""
    lang = await resolve_chat_language(db, chat_id, telegram_language)

    if command in ("start", "help"):
        await send_help_message(chat_id=chat_id, lang=lang)
    elif command == "language":
        await send_telegram_message(
            chat_id=chat_id,
            text=t(lang, "choose_language"),
            reply_markup=language_keyboard(),
        )
