from __future__ import annotations

import calendar
import logging
from datetime import datetime, timedelta

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.reminders import Reminder
from app.models.telegram import TelegramAccount
from app.services.telegram_service import reminder_keyboard, send_telegram_message

logger = logging.getLogger(__name__)

REMINDER_TYPE_LABELS = {
    "daily_checkin": "Дневник симптомов",
    "asit_visit": "АСИТ",
    "questionnaire": "Контрольный опрос",
    "custom": "Напоминание",
}

REMINDER_TYPE_ICONS = {
    "daily_checkin": "📝",
    "asit_visit": "💉",
    "questionnaire": "📋",
    "custom": "🔔",
}


def get_reminder_type_label(reminder_type: str) -> str:
    return REMINDER_TYPE_LABELS.get(reminder_type, "Напоминание")


def get_reminder_icon(reminder_type: str) -> str:
    return REMINDER_TYPE_ICONS.get(reminder_type, "🔔")


def build_reminder_message(reminder: Reminder) -> str:
    title = get_reminder_type_label(reminder.type)
    icon = get_reminder_icon(reminder.type)
    message = reminder.message or "Пора выполнить запланированное действие."

    return (
        f"{icon} Allergy Tracker\n\n"
        f"{title}\n"
        f"{message}\n\n"
        f"Запланировано: {reminder.scheduled_at.strftime('%d.%m.%Y %H:%M')}"
    )


def is_reminder_active_for_month(reminder: Reminder, now: datetime) -> bool:
    if not reminder.active_months:
        return True

    return now.month in reminder.active_months


def _add_months(value: datetime, months: int) -> datetime:
    month_index = value.month - 1 + months
    year = value.year + month_index // 12
    month = month_index % 12 + 1
    # 31 января + 1 месяц -> 28/29 февраля
    day = min(value.day, calendar.monthrange(year, month)[1])
    return value.replace(year=year, month=month, day=day)


def next_occurrence(scheduled_at: datetime, repeat_type: str, now: datetime) -> datetime:
    """
    Ближайшая дата отправки строго позже now для повторяющегося напоминания.
    Пропущенные периоды (сервер был выключен, Telegram не привязан) не
    досылаются пачкой — расписание просто перескакивает в будущее,
    сохраняя исходное время суток / день недели / число месяца.
    """
    if scheduled_at > now:
        return scheduled_at

    if repeat_type in ("daily", "weekly"):
        period = timedelta(days=1 if repeat_type == "daily" else 7)
        missed = (now - scheduled_at) // period + 1
        return scheduled_at + period * missed

    # monthly: считаем от исходной даты, чтобы 31-е число не "съезжало" до 28-го
    steps = (now.year - scheduled_at.year) * 12 + (now.month - scheduled_at.month)
    candidate = _add_months(scheduled_at, max(steps, 0))
    while candidate <= now:
        steps += 1
        candidate = _add_months(scheduled_at, steps)
    return candidate


async def send_due_reminders(db: AsyncSession, now: datetime | None = None) -> int:
    # scheduled_at хранится как наивное локальное время сервера
    now = now or datetime.now()

    res = await db.execute(
        select(Reminder, TelegramAccount.chat_id)
        .outerjoin(
            TelegramAccount,
            and_(
                TelegramAccount.user_id == Reminder.user_id,
                TelegramAccount.chat_id.is_not(None),
                TelegramAccount.is_active.is_(True),
            ),
        )
        .where(
            Reminder.is_active.is_(True),
            Reminder.scheduled_at <= now,
            or_(
                # повторяющиеся: scheduled_at — всегда следующая отправка
                Reminder.repeat_type != "none",
                # одноразовые: ещё не отправлено для текущего scheduled_at
                Reminder.sent_at.is_(None),
                Reminder.sent_at < Reminder.scheduled_at,
            ),
        )
        .order_by(Reminder.scheduled_at.asc())
    )
    rows = res.tuples().all()

    sent_count = 0

    for reminder, chat_id in rows:
        is_repeating = reminder.repeat_type != "none"

        if not is_reminder_active_for_month(reminder, now):
            if is_repeating:
                # не в сезон: пропускаем этот повтор, но двигаем расписание,
                # иначе напоминание будет выбираться каждую минуту
                reminder.scheduled_at = next_occurrence(reminder.scheduled_at, reminder.repeat_type, now)
                await db.commit()
            continue

        if not chat_id:
            continue

        try:
            ok = await send_telegram_message(
                chat_id=chat_id,
                text=build_reminder_message(reminder),
                reply_markup=reminder_keyboard(reminder.type),
            )
        except Exception:
            logger.exception("Failed to send reminder id=%s", reminder.id)
            ok = False

        if not ok:
            continue

        reminder.sent_at = now
        if is_repeating:
            reminder.scheduled_at = next_occurrence(reminder.scheduled_at, reminder.repeat_type, now)

        # коммитим сразу: если следующая отправка упадёт,
        # уже отправленные напоминания не уйдут повторно
        await db.commit()
        sent_count += 1

    return sent_count
