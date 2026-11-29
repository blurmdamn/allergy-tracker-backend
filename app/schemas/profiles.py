from datetime import date
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from app.core.timezones import is_valid_timezone

Sex = Literal["female", "male", "other"]


def validate_timezone_name(value: str | None) -> str | None:
    if value is not None and not is_valid_timezone(value):
        raise ValueError("timezone must be an IANA name, e.g. 'Asia/Almaty'")
    return value


class ProfileOut(BaseModel):
    full_name: str | None
    birth_date: date | None
    sex: str | None  # female / male / other
    timezone: str


class ProfileUpdate(BaseModel):
    full_name: str | None = Field(default=None, max_length=255)
    birth_date: date | None = None
    sex: Sex | None = None
    timezone: str | None = Field(default=None, description="IANA, например Asia/Almaty")

    _check_timezone = field_validator("timezone")(validate_timezone_name)
