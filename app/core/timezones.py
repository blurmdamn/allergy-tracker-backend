from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError, available_timezones

DEFAULT_TIMEZONE = "Asia/Almaty"


def is_valid_timezone(name: str) -> bool:
    if name not in available_timezones():
        return False
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return False
    return True


def get_zone(name: str | None) -> ZoneInfo:
    try:
        return ZoneInfo(name or DEFAULT_TIMEZONE)
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo(DEFAULT_TIMEZONE)


def local_now(tz_name: str | None, now_utc: datetime | None = None) -> datetime:
    """Текущее "настенное" время пользователя без tzinfo."""
    now_utc = now_utc or datetime.now(timezone.utc)
    if now_utc.tzinfo is None:
        now_utc = now_utc.replace(tzinfo=timezone.utc)
    return now_utc.astimezone(get_zone(tz_name)).replace(tzinfo=None)


def local_today(tz_name: str | None) -> date:
    return local_now(tz_name).date()


def to_local_naive(value: datetime | None, tz_name: str | None) -> datetime | None:
    """
    Время с tzinfo переводится в зону пользователя, наивное
    считается уже местным и не меняется.
    """
    if value is None or value.tzinfo is None:
        return value
    return value.astimezone(get_zone(tz_name)).replace(tzinfo=None)


def local_day_bounds_utc(day: date, tz_name: str | None) -> tuple[datetime, datetime]:
    """Начало и конец местных суток в UTC (наивные) — для полей, хранящихся в UTC."""
    zone = get_zone(tz_name)
    start = datetime.combine(day, datetime.min.time(), tzinfo=zone)
    end = datetime.combine(day + timedelta(days=1), datetime.min.time(), tzinfo=zone)
    to_utc = lambda value: value.astimezone(timezone.utc).replace(tzinfo=None)  # noqa: E731
    return to_utc(start), to_utc(end)
