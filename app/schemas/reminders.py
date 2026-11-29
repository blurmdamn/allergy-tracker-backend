from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, field_validator

Month = Annotated[int, Field(ge=1, le=12)]


def _to_naive_local(value: datetime | None) -> datetime | None:
    """
    scheduled_at хранится как наивное локальное время сервера
    (с ним сравнивает отправщик). Время с таймзоной переводим в локальное,
    иначе asyncpg падает на колонке TIMESTAMP WITHOUT TIME ZONE.
    """
    if value is not None and value.tzinfo is not None:
        return value.astimezone().replace(tzinfo=None)
    return value


class ReminderCreate(BaseModel):
    type: str
    repeat_type: str = "none"
    message: str = Field(min_length=1, max_length=512)
    scheduled_at: datetime
    active_months: list[Month] | None = None

    _normalize_scheduled_at = field_validator("scheduled_at")(_to_naive_local)


class ReminderUpdate(BaseModel):
    type: str | None = None
    repeat_type: str | None = None
    message: str | None = Field(default=None, min_length=1, max_length=512)
    scheduled_at: datetime | None = None
    active_months: list[Month] | None = None
    is_active: bool | None = None
    sent_at: datetime | None = None

    _normalize_dates = field_validator("scheduled_at", "sent_at")(_to_naive_local)


class ReminderOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int
    type: str
    repeat_type: str
    message: str
    scheduled_at: datetime
    active_months: list[int] | None = None
    is_active: bool
    sent_at: datetime | None = None
    created_at: datetime
