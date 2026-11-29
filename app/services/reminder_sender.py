from __future__ import annotations

import calendar
import logging
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.timezones import local_now
from app.models.checkins import DailyCheckin
from app.models.dicts import Medication
from app.models.meds import PatientMedication
from app.models.reminders import Reminder
from app.models.telegram import TelegramAccount
from app.models.users import User
from app.services.bot_texts import DEFAULT_LANGUAGE, TEXTS, t
from app.core.security import create_reminder_action_token
from app.services.push_service import get_user_subscriptions, send_push_to_subscriptions
from app.services.telegram_service import (
    CALLBACK_MEDICATION_TAKEN,
    CALLBACK_SNOOZE,
    reminder_keyboard,
    send_telegram_message,
)

logger = logging.getLogger(__name__)

# Самый "ранний" часовой пояс — UTC+14: верхняя граница для выборки из БД,
# точная проверка по зоне пользователя делается уже в Python.
MAX_UTC_OFFSET = timedelta(hours=14)

# куда ведёт нажатие на push-уведомление (маршруты фронтенда)
PUSH_OPEN_PATHS = {
    "daily_checkin": "/checkup",
    "medication": "/medications",
    "asit_visit": "/asit-schedule",
    "questionnaire": "/checkup",
}

REMINDER_TYPE_ICONS = {
    "daily_checkin": "📝",
    "medication": "💊",
    "asit_visit": "💉",
    "questionnaire": "📋",
    "custom": "🔔",
}


@dataclass
class DueReminder:
    reminder: Reminder
    local_now: datetime
    chat_id: int | None
    course: PatientMedication | None
    medication_name: str | None
    by_schedule: bool
    by_snooze: bool
    language: str = "ru"
    notifications_enabled: bool = True


def get_reminder_type_label(reminder_type: str, lang: str | None = None) -> str:
    key = f"type_{reminder_type}"
    return t(lang, key if key in TEXTS[DEFAULT_LANGUAGE] else "type_custom")


def get_reminder_icon(reminder_type: str) -> str:
    return REMINDER_TYPE_ICONS.get(reminder_type, "🔔")


def build_reminder_message(
    reminder: Reminder,
    medication_name: str | None = None,
    dose_text: str | None = None,
    lang: str | None = None,
) -> str:
    title = get_reminder_type_label(reminder.type, lang)
    icon = get_reminder_icon(reminder.type)
    message = reminder.message or t(lang, "reminder_default_message")

    lines = [f"{icon} Allergy Tracker", "", title, message]

    if reminder.type == "medication" and medication_name:
        medication_line = t(lang, "reminder_drug", name=medication_name)
        if dose_text:
            medication_line += f", {dose_text}"
        lines.append(medication_line)

    when = reminder.scheduled_at.strftime("%d.%m.%Y %H:%M")
    lines += ["", t(lang, "reminder_scheduled", when=when)]
    return "\n".join(lines)


def is_reminder_active_for_month(reminder: Reminder, now: datetime) -> bool:
    if not reminder.active_months:
        return True

    return now.month in reminder.active_months


def is_course_active_on(course: PatientMedication | None, day: date) -> bool:
    if course is None or not course.is_active:
        return False
    if course.started_at and day < course.started_at:
        return False
    if course.ended_at and day > course.ended_at:
        return False
    return True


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


def _is_pending_by_schedule(reminder: Reminder, now: datetime) -> bool:
    if reminder.scheduled_at > now:
        return False
    if reminder.repeat_type != "none":
        # у повторяющихся scheduled_at — всегда следующая отправка
        return True
    # одноразовые: ещё не отправлено для текущего scheduled_at
    return reminder.sent_at is None or reminder.sent_at < reminder.scheduled_at


def _mark_handled(item: DueReminder, *, sent: bool) -> None:
    """Закрывает сработавший повтор/отложенную отправку."""
    reminder = item.reminder

    if item.by_snooze:
        reminder.snoozed_until = None

    if item.by_schedule:
        if reminder.repeat_type != "none":
            reminder.scheduled_at = next_occurrence(reminder.scheduled_at, reminder.repeat_type, item.local_now)
        elif not sent:
            # одноразовое, которое отправлять уже не нужно (дневник заполнен,
            # курс закончился): считаем выполненным
            reminder.sent_at = item.local_now

    if sent:
        reminder.sent_at = item.local_now


async def _load_due_reminders(db: AsyncSession, now_utc: datetime) -> list[DueReminder]:
    upper_bound = now_utc.astimezone(timezone.utc).replace(tzinfo=None) + MAX_UTC_OFFSET

    res = await db.execute(
        select(
            Reminder,
            User.timezone,
            User.language,
            User.notifications_enabled,
            TelegramAccount.chat_id,
            PatientMedication,
            Medication.name,
        )
        .join(User, User.id == Reminder.user_id)
        .outerjoin(
            TelegramAccount,
            and_(
                TelegramAccount.user_id == Reminder.user_id,
                TelegramAccount.chat_id.is_not(None),
                TelegramAccount.is_active.is_(True),
            ),
        )
        .outerjoin(PatientMedication, PatientMedication.id == Reminder.patient_medication_id)
        .outerjoin(Medication, Medication.id == PatientMedication.medication_id)
        .where(
            Reminder.is_active.is_(True),
            User.is_active.is_(True),
            or_(
                Reminder.snoozed_until <= upper_bound,
                and_(
                    Reminder.scheduled_at <= upper_bound,
                    or_(
                        Reminder.repeat_type != "none",
                        Reminder.sent_at.is_(None),
                        Reminder.sent_at < Reminder.scheduled_at,
                    ),
                ),
            ),
        )
        .order_by(Reminder.scheduled_at.asc(), Reminder.id.asc())
    )

    due: list[DueReminder] = []
    for reminder, tz_name, language, notifications_enabled, chat_id, course, medication_name in res.tuples().all():
        now = local_now(tz_name, now_utc)
        by_snooze = reminder.snoozed_until is not None and reminder.snoozed_until <= now
        by_schedule = _is_pending_by_schedule(reminder, now)

        if by_snooze or by_schedule:
            due.append(
                DueReminder(
                    reminder=reminder,
                    local_now=now,
                    chat_id=chat_id,
                    course=course,
                    medication_name=medication_name,
                    by_schedule=by_schedule,
                    by_snooze=by_snooze,
                    language=language,
                    notifications_enabled=notifications_enabled,
                )
            )

    return due


async def _load_filled_checkins(db: AsyncSession, due: list[DueReminder]) -> set[tuple[int, date]]:
    """(user_id, дата) для напоминаний о дневнике, у которых дневник за сегодня уже заполнен."""
    wanted = {
        (item.reminder.user_id, item.local_now.date())
        for item in due
        if item.reminder.type == "daily_checkin"
    }
    if not wanted:
        return set()

    res = await db.execute(
        select(DailyCheckin.user_id, DailyCheckin.checkin_date).where(
            DailyCheckin.user_id.in_({user_id for user_id, _ in wanted}),
            DailyCheckin.checkin_date.in_({day for _, day in wanted}),
        )
    )
    return set(res.tuples().all()) & wanted


def _skip_reason(item: DueReminder, filled_checkins: set[tuple[int, date]]) -> str | None:
    reminder = item.reminder
    today = item.local_now.date()

    if not item.notifications_enabled:
        return "paused"

    if not is_reminder_active_for_month(reminder, item.local_now):
        return "off_season"

    if reminder.type == "medication" and not is_course_active_on(item.course, today):
        return "course_inactive"

    if reminder.type == "daily_checkin" and (reminder.user_id, today) in filled_checkins:
        return "checkin_filled"

    return None


def build_push_payload(item: DueReminder) -> dict:
    """Данные для service worker: текст, ссылка и кнопки действий."""
    reminder = item.reminder
    lang = item.language
    body = reminder.message or t(lang, "reminder_default_message")
    if reminder.type == "medication" and item.medication_name:
        drug = t(lang, "reminder_drug", name=item.medication_name)
        if item.course and item.course.dose_text:
            drug += f", {item.course.dose_text}"
        body = f"{body}\n{drug}"

    actions = []
    if reminder.type == "medication":
        actions.append({"action": CALLBACK_MEDICATION_TAKEN, "title": t(lang, "btn_taken")})
    actions.append({"action": CALLBACK_SNOOZE, "title": t(lang, "btn_snooze")})

    return {
        "title": f"{get_reminder_icon(reminder.type)} {get_reminder_type_label(reminder.type, lang)}",
        "body": body,
        "url": PUSH_OPEN_PATHS.get(reminder.type, "/"),
        "tag": f"reminder-{reminder.id}",
        "reminder_id": reminder.id,
        "actions": actions,
        "action_token": create_reminder_action_token(reminder.user_id, reminder.id),
    }


async def _deliver(db: AsyncSession, item: DueReminder, subscriptions: list) -> bool:
    """Отправляет во все каналы пользователя; True — если дошло хотя бы в один."""
    reminder = item.reminder
    delivered = False

    if item.chat_id:
        try:
            delivered = await send_telegram_message(
                chat_id=item.chat_id,
                text=build_reminder_message(
                    reminder,
                    medication_name=item.medication_name,
                    dose_text=item.course.dose_text if item.course else None,
                    lang=item.language,
                ),
                reply_markup=reminder_keyboard(reminder.type, reminder_id=reminder.id, lang=item.language),
            )
        except Exception:
            logger.exception("Failed to send reminder id=%s to Telegram", reminder.id)

    if subscriptions:
        try:
            delivered = await send_push_to_subscriptions(db, subscriptions, build_push_payload(item)) or delivered
        except Exception:
            logger.exception("Failed to send reminder id=%s via push", reminder.id)

    return delivered


async def send_due_reminders(db: AsyncSession, now: datetime | None = None) -> int:
    """
    Отправляет напоминания, время которых наступило по часам пользователя.
    now — момент в UTC (с tzinfo или наивный UTC); по умолчанию текущее время.
    """
    now_utc = now or datetime.now(timezone.utc)
    if now_utc.tzinfo is None:
        now_utc = now_utc.replace(tzinfo=timezone.utc)

    due = await _load_due_reminders(db, now_utc)
    filled_checkins = await _load_filled_checkins(db, due)
    push_subscriptions = await get_user_subscriptions(db, {item.reminder.user_id for item in due})

    sent_count = 0

    for item in due:
        reminder = item.reminder
        reason = _skip_reason(item, filled_checkins)

        if reason in ("off_season", "paused") and reminder.repeat_type == "none":
            # одноразовое ждёт своего сезона / снятия паузы
            continue

        if reason is not None:
            # повтор пропускаем, но двигаем расписание,
            # иначе напоминание будет выбираться каждую минуту
            _mark_handled(item, sent=False)
            await db.commit()
            continue

        subscriptions = push_subscriptions.get(reminder.user_id, [])
        if not item.chat_id and not subscriptions:
            # некуда отправлять: ждём, пока появится Telegram или push
            continue

        ok = await _deliver(db, item, subscriptions)
        if not ok:
            continue

        _mark_handled(item, sent=True)

        # коммитим сразу: если следующая отправка упадёт,
        # уже отправленные напоминания не уйдут повторно
        await db.commit()
        sent_count += 1

    return sent_count
