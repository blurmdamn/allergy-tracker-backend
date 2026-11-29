"""
Напоминания, которые создаются автоматически:
- о приёме лекарства по схеме курса (сколько раз в день / раз в N часов);
- о дневнике симптомов — после привязки Telegram.
"""
from __future__ import annotations

from datetime import datetime, time, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.timezones import local_now
from app.models.meds import PatientMedication
from app.models.reminders import Reminder
from app.models.users import User
from app.services.bot_texts import t

DEFAULT_CHECKIN_REMINDER_TIME = time(21, 0)

MAX_REMINDERS_PER_COURSE = 12

# Удобное время приёма при N приёмах в день
_TIMES_BY_FREQUENCY: dict[int, list[time]] = {
    1: [time(9, 0)],
    2: [time(9, 0), time(21, 0)],
    3: [time(8, 0), time(14, 0), time(20, 0)],
    4: [time(8, 0), time(12, 0), time(16, 0), time(20, 0)],
}

_DAY_START = time(8, 0)


def suggest_reminder_times(times_per_day: int | None, interval_hours: int | None) -> list[time]:
    """Время напоминаний по схеме приёма; без схемы — один раз утром."""
    if times_per_day and times_per_day in _TIMES_BY_FREQUENCY:
        return _TIMES_BY_FREQUENCY[times_per_day]

    if times_per_day and times_per_day > 4:
        # равномерно с 08:00 до 22:00
        step = timedelta(hours=14) / (min(times_per_day, MAX_REMINDERS_PER_COURSE) - 1)
        start = datetime.combine(datetime.min.date(), _DAY_START)
        return [(start + step * i).time().replace(second=0, microsecond=0)
                for i in range(min(times_per_day, MAX_REMINDERS_PER_COURSE))]

    if interval_hours and 0 < interval_hours < 24:
        start = datetime.combine(datetime.min.date(), _DAY_START)
        count = min(24 // interval_hours, MAX_REMINDERS_PER_COURSE)
        return [(start + timedelta(hours=interval_hours * i)).time() for i in range(count)]

    return [time(9, 0)]


def first_run_at(at: time, local: datetime, earliest_day=None) -> datetime:
    """Ближайший момент с этим временем суток (не раньше earliest_day), строго позже local."""
    scheduled = datetime.combine(max(local.date(), earliest_day or local.date()), at)
    if scheduled <= local:
        scheduled += timedelta(days=1)
    return scheduled


async def create_medication_reminders(
    db: AsyncSession,
    *,
    user: User,
    course: PatientMedication,
    medication_name: str | None,
    times: list[time],
) -> list[Reminder]:
    """
    Создаёт ежедневные напоминания о лекарстве (без commit).
    Время, на которое у курса уже есть напоминание, пропускается.
    """
    res = await db.execute(
        select(Reminder.scheduled_at).where(Reminder.patient_medication_id == course.id)
    )
    existing = {value.time().replace(second=0, microsecond=0) for value in res.scalars().all()}

    local = local_now(user.timezone)
    message = (
        t(user.language, "auto_medication_message", name=medication_name)
        if medication_name
        else t(user.language, "auto_medication_message_generic")
    )

    created: list[Reminder] = []
    for at in sorted({t.replace(second=0, microsecond=0, tzinfo=None) for t in times}):
        if at in existing:
            continue
        reminder = Reminder(
            user_id=user.id,
            type="medication",
            repeat_type="daily",
            message=message,
            scheduled_at=first_run_at(at, local, course.started_at),
            patient_medication_id=course.id,
            is_active=True,
        )
        db.add(reminder)
        created.append(reminder)

    return created


async def ensure_daily_checkin_reminder(db: AsyncSession, user_id: int) -> Reminder | None:
    """
    Включает ежедневное напоминание о дневнике в 21:00, если у пользователя
    ещё нет ни одного напоминания о дневнике (без commit).
    """
    res = await db.execute(
        select(Reminder.id).where(
            Reminder.user_id == user_id,
            Reminder.type == "daily_checkin",
        )
    )
    if res.first():
        return None

    user = await db.get(User, user_id)
    if user is None:
        return None

    reminder = Reminder(
        user_id=user_id,
        type="daily_checkin",
        repeat_type="daily",
        message=t(user.language, "auto_checkin_message"),
        scheduled_at=first_run_at(DEFAULT_CHECKIN_REMINDER_TIME, local_now(user.timezone), None),
        is_active=True,
    )
    db.add(reminder)
    return reminder
