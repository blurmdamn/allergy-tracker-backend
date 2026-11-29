"""
Обработка кнопок под напоминаниями (Telegram и push-уведомления):
- "✅ Принял(а)" — записывает приём лекарства в журнал;
- "⏰ Через 1 час" — откладывает напоминание.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.timezones import local_now
from app.models.meds import MedicationIntakeLog
from app.models.reminders import Reminder
from app.models.telegram import TelegramAccount
from app.models.users import User
from app.services.bot_texts import t
from app.services.telegram_service import (
    CALLBACK_MEDICATION_TAKEN,
    answer_callback_query,
    edit_message_reply_markup,
    parse_reminder_callback,
    reminder_keyboard,
)

SNOOZE_DELAY = timedelta(hours=1)

# повторное нажатие "Принял(а)" в течение этого времени не создаёт второй записи
INTAKE_DEDUP_WINDOW = timedelta(minutes=10)


def is_reminder_callback(data: str | None) -> bool:
    return parse_reminder_callback(data) is not None


async def _load_owned_reminder(
    db: AsyncSession,
    reminder_id: int,
    chat_id: int,
) -> tuple[Reminder, str, str] | None:
    """Напоминание, зона и язык пользователя, если чат действительно привязан к его владельцу."""
    res = await db.execute(
        select(Reminder, User.timezone, User.language)
        .join(User, User.id == Reminder.user_id)
        .join(TelegramAccount, TelegramAccount.user_id == Reminder.user_id)
        .where(
            Reminder.id == reminder_id,
            TelegramAccount.chat_id == chat_id,
            TelegramAccount.is_active.is_(True),
        )
    )
    row = res.tuples().first()
    return (row[0], row[1], row[2]) if row else None


async def log_medication_taken(
    db: AsyncSession,
    reminder: Reminder,
    lang: str,
    note_key: str = "intake_note",
) -> str:
    if reminder.patient_medication_id is None:
        return t(lang, "cb_not_medication")

    # logged_at хранится в UTC без tzinfo, как в API журнала
    now_utc = datetime.now(timezone.utc).replace(tzinfo=None)

    recent_res = await db.execute(
        select(MedicationIntakeLog.id).where(
            MedicationIntakeLog.patient_medication_id == reminder.patient_medication_id,
            MedicationIntakeLog.logged_at >= now_utc - INTAKE_DEDUP_WINDOW,
        )
    )
    if recent_res.first():
        return t(lang, "cb_taken_already")

    db.add(
        MedicationIntakeLog(
            patient_medication_id=reminder.patient_medication_id,
            logged_at=now_utc,
            note=t(lang, note_key),
        )
    )
    await db.commit()
    return t(lang, "cb_taken")


async def snooze_reminder(db: AsyncSession, reminder: Reminder, tz_name: str, lang: str) -> str:
    snoozed_until = local_now(tz_name) + SNOOZE_DELAY
    reminder.snoozed_until = snoozed_until
    await db.commit()
    return t(lang, "cb_snoozed", time=snoozed_until.strftime("%H:%M"))


async def process_reminder_callback(db: AsyncSession, callback_query: dict[str, Any]) -> None:
    callback_query_id = callback_query.get("id")
    parsed = parse_reminder_callback(callback_query.get("data"))

    message = callback_query.get("message") or {}
    chat_id = (message.get("chat") or {}).get("id")
    message_id = message.get("message_id")

    if parsed is None or not chat_id:
        if callback_query_id:
            await answer_callback_query(callback_query_id)
        return

    action, reminder_id = parsed
    owned = await _load_owned_reminder(db, reminder_id, int(chat_id))

    if owned is None:
        text = t((callback_query.get("from") or {}).get("language_code"), "cb_not_found")
    else:
        reminder, tz_name, lang = owned
        if action == CALLBACK_MEDICATION_TAKEN:
            text = await log_medication_taken(db, reminder, lang)
        else:
            text = await snooze_reminder(db, reminder, tz_name, lang)

        if message_id:
            # убираем кнопки действий, ссылки на приложение оставляем
            await edit_message_reply_markup(
                int(chat_id),
                int(message_id),
                reminder_keyboard(reminder.type, include_actions=False, lang=lang),
            )

    if callback_query_id:
        await answer_callback_query(callback_query_id, text=text)


async def apply_reminder_action(db: AsyncSession, *, user_id: int, reminder_id: int, action: str) -> str | None:
    """Действие из push-уведомления. None — напоминание не найдено/не принадлежит пользователю."""
    res = await db.execute(
        select(Reminder, User.timezone, User.language)
        .join(User, User.id == Reminder.user_id)
        .where(Reminder.id == reminder_id, Reminder.user_id == user_id)
    )
    row = res.tuples().first()
    if row is None:
        return None

    reminder, tz_name, lang = row
    if action == CALLBACK_MEDICATION_TAKEN:
        return await log_medication_taken(db, reminder, lang, note_key="intake_note_push")
    return await snooze_reminder(db, reminder, tz_name, lang)
