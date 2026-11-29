from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

Month = Annotated[int, Field(ge=1, le=12)]

# Все даты напоминаний — местное время пользователя (см. users.timezone).
# Время с часовым поясом (например "...+05:00") переводится в зону пользователя.


class ReminderCreate(BaseModel):
    type: str = Field(description="daily_checkin | medication | asit_visit | questionnaire | custom")
    repeat_type: str = "none"
    message: str = Field(min_length=1, max_length=512)
    scheduled_at: datetime
    active_months: list[Month] | None = None
    patient_medication_id: int | None = Field(
        default=None,
        description="Курс лекарства; обязателен для type=medication",
    )


class ReminderUpdate(BaseModel):
    type: str | None = None
    repeat_type: str | None = None
    message: str | None = Field(default=None, min_length=1, max_length=512)
    scheduled_at: datetime | None = None
    active_months: list[Month] | None = None
    is_active: bool | None = None
    sent_at: datetime | None = None
    patient_medication_id: int | None = None


class ReminderOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int
    type: str
    repeat_type: str
    message: str
    scheduled_at: datetime
    active_months: list[int] | None = None
    patient_medication_id: int | None = None
    is_active: bool
    sent_at: datetime | None = None
    snoozed_until: datetime | None = None
    created_at: datetime
