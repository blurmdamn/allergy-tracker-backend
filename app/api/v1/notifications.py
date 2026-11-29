from datetime import time

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_user, get_db
from app.core.timezones import local_now
from app.models.push import PushSubscription
from app.models.reminders import Reminder
from app.models.telegram import TelegramAccount
from app.models.users import User
from app.schemas.notifications import NotificationSettingsOut, NotificationSettingsUpdate
from app.services.auto_reminders import first_run_at
from app.services.bot_texts import t

router = APIRouter(prefix="/me/notification-settings", tags=["Notifications"])


async def _daily_checkin_reminders(db: AsyncSession, user_id: int) -> list[Reminder]:
    res = await db.execute(
        select(Reminder)
        .where(
            Reminder.user_id == user_id,
            Reminder.type == "daily_checkin",
            Reminder.repeat_type == "daily",
        )
        .order_by(Reminder.is_active.desc(), Reminder.id.asc())
    )
    return list(res.scalars().all())


async def _settings_out(db: AsyncSession, user: User) -> NotificationSettingsOut:
    reminders = await _daily_checkin_reminders(db, user.id)
    active = next((r for r in reminders if r.is_active), None)

    linked_res = await db.execute(
        select(TelegramAccount.id).where(
            TelegramAccount.user_id == user.id,
            TelegramAccount.chat_id.is_not(None),
            TelegramAccount.is_active.is_(True),
        )
    )

    return NotificationSettingsOut(
        notifications_enabled=user.notifications_enabled,
        language=user.language,
        timezone=user.timezone,
        checkin_reminder_time=active.scheduled_at.time() if active else None,
        telegram_linked=linked_res.first() is not None,
        push_devices=await db.scalar(
            select(func.count()).select_from(PushSubscription).where(PushSubscription.user_id == user.id)
        ) or 0,
    )


@router.get("", response_model=NotificationSettingsOut)
async def get_my_notification_settings(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await _settings_out(db, user)


@router.put("", response_model=NotificationSettingsOut)
async def update_my_notification_settings(
    payload: NotificationSettingsUpdate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if payload.notifications_enabled is not None:
        user.notifications_enabled = payload.notifications_enabled

    if payload.language is not None:
        user.language = payload.language

    if "checkin_reminder_time" in payload.model_fields_set:
        await _set_checkin_reminder_time(db, user, payload.checkin_reminder_time)

    await db.commit()
    return await _settings_out(db, user)


async def _set_checkin_reminder_time(db: AsyncSession, user: User, at: time | None) -> None:
    """
    Ежедневное напоминание о дневнике: одно на пользователя.
    Меняем время существующего, создаём, если его нет, null — выключаем.
    """
    reminders = await _daily_checkin_reminders(db, user.id)

    if at is None:
        for reminder in reminders:
            reminder.is_active = False
        return

    scheduled = first_run_at(at.replace(second=0, microsecond=0, tzinfo=None), local_now(user.timezone))

    if reminders:
        main, *others = reminders
        main.scheduled_at = scheduled
        main.is_active = True
        main.snoozed_until = None
        # дубли выключаем, чтобы не приходило два напоминания в день
        for reminder in others:
            reminder.is_active = False
        return

    db.add(
        Reminder(
            user_id=user.id,
            type="daily_checkin",
            repeat_type="daily",
            message=t(user.language, "auto_checkin_message"),
            scheduled_at=scheduled,
            is_active=True,
        )
    )
