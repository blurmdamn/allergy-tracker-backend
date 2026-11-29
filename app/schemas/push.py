from typing import Literal

from pydantic import BaseModel, Field


class PushConfigOut(BaseModel):
    enabled: bool
    public_key: str | None = None


class PushKeys(BaseModel):
    p256dh: str = Field(min_length=1, max_length=255)
    auth: str = Field(min_length=1, max_length=255)


class PushSubscriptionIn(BaseModel):
    """Формат PushSubscription.toJSON() из браузера."""
    endpoint: str = Field(min_length=10, max_length=2048)
    keys: PushKeys


class PushUnsubscribeIn(BaseModel):
    endpoint: str = Field(min_length=10, max_length=2048)


class PushActionIn(BaseModel):
    token: str
    action: Literal["med_taken", "snooze"]


class PushActionOut(BaseModel):
    message: str
