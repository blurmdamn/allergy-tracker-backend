from datetime import time
from typing import Literal

from pydantic import BaseModel, Field

BotLanguage = Literal["ru", "en"]


class NotificationSettingsOut(BaseModel):
    notifications_enabled: bool
    language: str
    timezone: str
    # время ежедневного напоминания о дневнике; None — выключено
    checkin_reminder_time: time | None = None
    telegram_linked: bool


class NotificationSettingsUpdate(BaseModel):
    notifications_enabled: bool | None = Field(default=None, description="false — пауза всех напоминаний")
    language: BotLanguage | None = Field(default=None, description="Язык Telegram-бота")
    checkin_reminder_time: time | None = Field(
        default=None,
        description="Время ежедневного напоминания о дневнике; null — выключить",
    )
