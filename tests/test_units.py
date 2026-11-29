from datetime import datetime

import pytest

from app.api.v1.checkins import calculate_medication_score, get_severity_level
from app.services.reminder_sender import next_occurrence
from app.services.telegram_service import extract_start_token


@pytest.mark.parametrize(
    ("scheduled", "repeat", "now", "expected"),
    [
        # уже в будущем — не трогаем
        ("2026-01-10 09:00", "daily", "2026-01-05 12:00", "2026-01-10 09:00"),
        # ровно в момент отправки -> следующий день
        ("2026-01-05 09:00", "daily", "2026-01-05 09:00", "2026-01-06 09:00"),
        # пропущенные дни не досылаются пачкой
        ("2026-01-01 09:00", "daily", "2026-01-05 12:00", "2026-01-06 09:00"),
        ("2026-01-01 09:00", "daily", "2026-01-05 08:00", "2026-01-05 09:00"),
        ("2026-01-01 09:00", "weekly", "2026-01-20 10:00", "2026-01-22 09:00"),
        ("2026-01-15 09:00", "monthly", "2026-01-15 09:00", "2026-02-15 09:00"),
        # 31-е число не "съезжает" навсегда до 28-го
        ("2026-01-31 09:00", "monthly", "2026-01-31 10:00", "2026-02-28 09:00"),
        ("2026-01-31 09:00", "monthly", "2026-02-28 10:00", "2026-03-31 09:00"),
        ("2025-11-30 09:00", "monthly", "2026-02-10 00:00", "2026-02-28 09:00"),
    ],
)
def test_next_occurrence(scheduled, repeat, now, expected):
    fmt = "%Y-%m-%d %H:%M"
    result = next_occurrence(datetime.strptime(scheduled, fmt), repeat, datetime.strptime(now, fmt))
    assert result == datetime.strptime(expected, fmt)


@pytest.mark.parametrize(
    ("text", "token"),
    [
        (None, None),
        ("", None),
        ("/start", None),
        ("/start abc", "abc"),
        ("/start@my_bot abc", "abc"),
        ("  /start   abc  ", "abc"),
        ("/help abc", None),
        ("hello", None),
    ],
)
def test_extract_start_token(text, token):
    assert extract_start_token(text) == token


def test_severity_levels():
    assert [get_severity_level(x) for x in (0, 1, 5, 6, 10, 11, 15, 16, 21)] == [
        "none", "mild", "mild", "moderate", "moderate", "high", "high", "severe", "severe",
    ]


def test_medication_score():
    assert [calculate_medication_score(n) for n in (-1, 0, 1, 2, 5)] == [0, 0, 1, 2, 2]
