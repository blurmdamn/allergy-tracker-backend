"""Автонапоминания, настройки уведомлений и язык бота."""
from datetime import datetime
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import select

from app.db.session import AsyncSessionLocal
from app.models.reminders import Reminder
from app.models.telegram import TelegramAccount
from app.models.users import User
from app.services.auto_reminders import suggest_reminder_times
from app.services.bot_texts import TEXTS, normalize_language, t
from app.services.reminder_sender import send_due_reminders
from app.services.telegram_service import extract_command


@pytest.mark.parametrize(
    ("times_per_day", "interval_hours", "expected"),
    [
        (None, None, ["09:00"]),
        (1, None, ["09:00"]),
        (2, None, ["09:00", "21:00"]),
        (3, None, ["08:00", "14:00", "20:00"]),
        (6, None, ["08:00", "10:48", "13:36", "16:24", "19:12", "22:00"]),
        (None, 8, ["08:00", "16:00", "00:00"]),
        (None, 12, ["08:00", "20:00"]),
    ],
)
def test_suggest_reminder_times(times_per_day, interval_hours, expected):
    result = suggest_reminder_times(times_per_day, interval_hours)
    assert [x.strftime("%H:%M") for x in result] == expected


def test_bot_texts_have_same_keys():
    keys = {lang: set(texts) for lang, texts in TEXTS.items()}
    assert all(k == keys["ru"] for k in keys.values()), keys


def test_language_helpers():
    assert normalize_language("en-US") == "en"
    assert normalize_language("kk") == "kk"
    assert normalize_language("de") == "ru"
    assert normalize_language(None) == "ru"
    assert t("en", "cb_snoozed", time="10:00") == "I'll remind you at 10:00 ⏰"
    assert extract_command("/language@my_bot") == "language"
    assert extract_command("/help") == "help"
    assert extract_command("hello") is None


async def _user(email: str) -> User:
    async with AsyncSessionLocal() as db:
        return (await db.execute(select(User).where(User.email == email))).scalar_one()


async def test_course_reminders_created_and_deduplicated(client, auth_headers):
    meds = (await client.get("/dict/medications")).json()
    r = await client.post(
        "/me/medications",
        headers=auth_headers,
        json={"medication_code": meds[0]["code"], "times_per_day": 2, "reminder_times": ["09:00", "21:00"]},
    )
    assert r.status_code == 200, r.text
    course_id = r.json()["id"]

    reminders = (await client.get("/me/reminders", headers=auth_headers)).json()
    mine = [x for x in reminders if x["patient_medication_id"] == course_id]
    assert sorted(x["scheduled_at"][11:16] for x in mine) == ["09:00", "21:00"]
    assert all(x["type"] == "medication" and x["repeat_type"] == "daily" for x in mine)
    assert meds[0]["name"] in mine[0]["message"]

    # повторный вызов не создаёт дублей, новое время добавляется
    r = await client.post(f"/me/medications/{course_id}/reminders", headers=auth_headers, json={})
    assert r.json() == []
    r = await client.post(f"/me/medications/{course_id}/reminders", headers=auth_headers, json={"times": ["13:30"]})
    assert [x["scheduled_at"][11:16] for x in r.json()] == ["13:30"]


async def test_telegram_link_enables_checkin_reminder(client, auth_headers, unique_email):
    from app.services.telegram_service import process_telegram_start_message

    token = (await client.get("/me/telegram/link", headers=auth_headers)).json()["link_token"]
    send = AsyncMock(return_value=True)
    with patch("app.services.telegram_service.send_telegram_message", new=send):
        async with AsyncSessionLocal() as db:
            await process_telegram_start_message(
                db, chat_id=50_000_000 + (await _user(unique_email)).id, token=token,
                username=None, first_name=None, language_code="ru",
            )
    assert "21:00" in send.await_args.kwargs["text"]

    settings_ = (await client.get("/me/notification-settings", headers=auth_headers)).json()
    assert settings_["checkin_reminder_time"] == "21:00:00"
    assert settings_["telegram_linked"] is True

    # повторная привязка не создаёт второе напоминание
    reminders = (await client.get("/me/reminders", headers=auth_headers)).json()
    assert len([x for x in reminders if x["type"] == "daily_checkin"]) == 1


async def test_notification_settings(client, auth_headers):
    r = await client.get("/me/notification-settings", headers=auth_headers)
    assert r.json() == {
        "notifications_enabled": True,
        "language": "ru",
        "timezone": "Asia/Almaty",
        "checkin_reminder_time": None,
        "telegram_linked": False,
        "push_devices": 0,
    }

    r = await client.put(
        "/me/notification-settings",
        headers=auth_headers,
        json={"checkin_reminder_time": "20:30", "language": "en"},
    )
    assert r.status_code == 200
    assert r.json()["checkin_reminder_time"] == "20:30:00"
    assert r.json()["language"] == "en"

    # смена времени не создаёт второе напоминание
    await client.put("/me/notification-settings", headers=auth_headers, json={"checkin_reminder_time": "19:00"})
    reminders = [x for x in (await client.get("/me/reminders", headers=auth_headers)).json() if x["type"] == "daily_checkin"]
    assert len(reminders) == 1
    assert reminders[0]["scheduled_at"][11:16] == "19:00"
    assert reminders[0]["message"].startswith("Fill in")  # язык пользователя

    r = await client.put("/me/notification-settings", headers=auth_headers, json={"checkin_reminder_time": None})
    assert r.json()["checkin_reminder_time"] is None

    r = await client.put("/me/notification-settings", headers=auth_headers, json={"language": "de"})
    assert r.status_code == 422

    # поля, которых нет в запросе, не меняются
    r = await client.put("/me/notification-settings", headers=auth_headers, json={"notifications_enabled": False})
    assert r.json()["language"] == "en"
    assert r.json()["notifications_enabled"] is False


async def test_paused_notifications_and_english_messages(client, auth_headers, unique_email):
    user = await _user(unique_email)
    chat_id = 60_000_000 + user.id
    async with AsyncSessionLocal() as db:
        db.add(TelegramAccount(user_id=user.id, link_token=f"n-{user.id}", chat_id=chat_id))
        reminder = Reminder(
            user_id=user.id, type="daily_checkin", repeat_type="daily",
            message="m", scheduled_at=datetime(2032, 1, 1, 9, 0),
        )
        db.add(reminder)
        await db.commit()
        reminder_id = reminder.id

    async def run(at):
        send = AsyncMock(return_value=True)
        with patch("app.services.reminder_sender.send_telegram_message", new=send):
            async with AsyncSessionLocal() as db:
                await send_due_reminders(db, now=at)
        return [c for c in send.await_args_list if c.kwargs["chat_id"] == chat_id]

    await client.put(
        "/me/notification-settings", headers=auth_headers,
        json={"notifications_enabled": False, "language": "en"},
    )
    assert await run(datetime(2032, 1, 1, 5, 0)) == []  # 10:00 Алматы, но пауза
    async with AsyncSessionLocal() as db:
        # повтор пропущен, расписание сдвинуто — после снятия паузы не будет "догоняющей" отправки
        assert (await db.get(Reminder, reminder_id)).scheduled_at == datetime(2032, 1, 2, 9, 0)

    await client.put("/me/notification-settings", headers=auth_headers, json={"notifications_enabled": True})
    calls = await run(datetime(2032, 1, 2, 4, 0))
    assert len(calls) == 1
    assert "Symptom diary" in calls[0].kwargs["text"]
    buttons = [b["text"] for row in calls[0].kwargs["reply_markup"]["inline_keyboard"] for b in row]
    assert "⏰ In 1 hour" in buttons


async def test_bot_language_switch_from_telegram(client, auth_headers, unique_email):
    from app.services.telegram_service import process_callback_query, process_command

    user = await _user(unique_email)
    chat_id = 70_000_000 + user.id
    async with AsyncSessionLocal() as db:
        db.add(TelegramAccount(user_id=user.id, link_token=f"l-{user.id}", chat_id=chat_id))
        await db.commit()

    send = AsyncMock(return_value=True)
    answer = AsyncMock()
    with patch("app.services.telegram_service.send_telegram_message", new=send), \
            patch("app.services.telegram_service.answer_callback_query", new=answer):
        async with AsyncSessionLocal() as db:
            await process_command(db, chat_id=chat_id, command="language", telegram_language="ru")
        assert send.await_args.kwargs["text"] == "Выберите язык бота:"

        async with AsyncSessionLocal() as db:
            await process_callback_query(
                db, {"id": "x", "data": "lang:en", "message": {"message_id": 1, "chat": {"id": chat_id}}}
            )
        assert answer.await_args.kwargs["text"] == "Bot language: English ✅"
        assert send.await_args.kwargs["text"].startswith("ℹ️ Which reminders")

    assert (await client.get("/me/notification-settings", headers=auth_headers)).json()["language"] == "en"
