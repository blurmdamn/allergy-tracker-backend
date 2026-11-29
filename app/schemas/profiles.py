from datetime import date
from typing import Literal

from pydantic import BaseModel, Field

Sex = Literal["female", "male", "other"]


class ProfileOut(BaseModel):
    full_name: str | None
    birth_date: date | None
    sex: str | None  # female / male / other


class ProfileUpdate(BaseModel):
    full_name: str | None = Field(default=None, max_length=255)
    birth_date: date | None = None
    sex: Sex | None = None
