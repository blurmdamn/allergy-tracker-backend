from __future__ import annotations

import logging
from datetime import datetime
from secrets import token_urlsafe
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.telegram import TelegramAccount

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


def main_menu_keyboard() -> dict[str, Any] | None:
    buttons: list[list[dict[str, str]]] = []

    app_url = build_frontend_url("/")

    if app_url:
        buttons.append(
            [
                {
                    "text": "Открыть Allergy Tracker",
                    "url": app_url,
                }
            ]
        )

    buttons.append(
        [
            {
                "text": "Что я буду получать?",
                "callback_data": "help_reminders",
            }
        ]
    )

    buttons.append(
        [
            {
                "text": "Как отключить Telegram?",
                "callback_data": "unlink_info",
            }
        ]
    )

    return build_inline_keyboard(buttons) if buttons else None


REMINDER_PRIMARY_LINKS = {
    "daily_checkin": ("Открыть дневник", "/daily-checkin"),
    "medication": ("Мои лекарства", "/medications"),
    "asit_visit": ("Открыть график АСИТ", "/asit"),
    "questionnaire": ("Открыть мониторинг", "/daily-checkin"),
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
) -> dict[str, Any] | None:
    buttons: list[list[dict[str, str]]] = []

    if include_actions and reminder_id is not None:
        actions: list[dict[str, str]] = []
        if reminder_type == "medication":
            actions.append(
                {
                    "text": "✅ Принял(а)",
                    "callback_data": build_reminder_callback(CALLBACK_MEDICATION_TAKEN, reminder_id),
                }
            )
        actions.append(
            {
                "text": "⏰ Через 1 час",
                "callback_data": build_reminder_callback(CALLBACK_SNOOZE, reminder_id),
            }
        )
        buttons.append(actions)

    primary_text, primary_path = REMINDER_PRIMARY_LINKS.get(
        reminder_type,
        ("Открыть приложение", "/"),
    )
    primary_url = build_frontend_url(primary_path)

    if primary_url:
        buttons.append([{"text": primary_text, "url": primary_url}])

    statistics_url = build_frontend_url("/results")

    if statistics_url:
        buttons.append([{"text": "Моя статистика", "url": statistics_url}])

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


async def send_start_success_message(chat_id: int) -> None:
    await send_telegram_message(
        chat_id=chat_id,
        text=(
            "✅ Telegram успешно подключён к Allergy Tracker.\n\n"
            "Теперь вы сможете получать напоминания:\n"
            "• заполнить дневник симптомов;\n"
            "• принять лекарство;\n"
            "• запланировать визит по АСИТ;\n"
            "• пройти контрольный опрос.\n\n"
            "Настроить напоминания можно на странице «Настройка напоминаний»."
        ),
        reply_markup=main_menu_keyboard(),
    )


async def send_start_failed_message(chat_id: int) -> None:
    await send_telegram_message(
        chat_id=chat_id,
        text=(
            "Не удалось привязать Telegram.\n\n"
            "Откройте страницу «Настройка напоминаний» в Allergy Tracker "
            "и отсканируйте QR-код ещё раз."
        ),
        reply_markup=None,
    )


async def send_help_message(chat_id: int) -> None:
    await send_telegram_message(
        chat_id=chat_id,
        text=(
            "ℹ️ Какие напоминания можно получать?\n\n"
            "1. Дневник симптомов — напоминание заполнить ежедневный мониторинг.\n"
            "2. Лекарства — напоминание принять препарат; кнопка «Принял(а)» "
            "сразу отмечает приём в журнале.\n"
            "3. АСИТ — напоминание о следующем визите или инъекции.\n"
            "4. Контрольный опрос — напоминание пройти оценку состояния.\n\n"
            "Кнопка «Через 1 час» откладывает напоминание.\n"
            "Если дневник за сегодня уже заполнен, напоминание о нём не придёт.\n\n"
            "Каждое напоминание создаётся в веб-приложении Allergy Tracker."
        ),
        reply_markup=main_menu_keyboard(),
    )


async def send_unlink_info_message(chat_id: int) -> None:
    await send_telegram_message(
        chat_id=chat_id,
        text=(
            "Отключить Telegram можно в веб-приложении на странице "
            "«Настройка напоминаний».\n\n"
            "Это сделано для безопасности: отключение выполняется только "
            "из авторизованного аккаунта."
        ),
        reply_markup=main_menu_keyboard(),
    )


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
) -> bool:
    res = await db.execute(
        select(TelegramAccount).where(TelegramAccount.link_token == token)
    )
    account = res.scalar_one_or_none()

    if not account:
        await send_start_failed_message(chat_id)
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
    account.linked_at = datetime.utcnow()
    account.is_active = True
    # Ссылка одноразовая: иначе любой, кто увидел QR-код/ссылку,
    # смог бы позже перепривязать напоминания к своему чату.
    account.link_token = generate_link_token()

    await db.commit()

    await send_start_success_message(chat_id)

    return True


async def process_callback_query(callback_query: dict[str, Any]) -> None:
    callback_query_id = callback_query.get("id")
    data = callback_query.get("data")

    message = callback_query.get("message") or {}
    chat = message.get("chat") or {}
    chat_id = chat.get("id")

    if callback_query_id:
        await answer_callback_query(callback_query_id)

    if not chat_id:
        return

    if data == "help_reminders":
        await send_help_message(chat_id=int(chat_id))
        return

    if data == "unlink_info":
        await send_unlink_info_message(chat_id=int(chat_id))
        return