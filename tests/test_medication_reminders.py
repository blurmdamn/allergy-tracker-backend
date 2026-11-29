"""Напоминания о лекарствах, часовые пояса, умный чекап и кнопки в Telegram."""
from datetime import date, datetime
from unittest.mock import AsyncMock, patch

from sqlalchemy import select

from app.db.session import AsyncSessionLocal
from app.models.checkins import DailyCheckin
from app.models.meds import MedicationIntakeLog
from app.models.reminders import Reminder
from app.models.telegram import TelegramAccount
from app.models.users import User
from app.services.reminder_actions import process_reminder_callback
from app.services.reminder_sender import send_due_reminders

SENDER_SEND = "app.services.reminder_sender.send_telegram_message"


async def _setup_user(email: str, *, tz: str = "Asia/Almaty", chat_offset: int = 0) -> tuple[int, int]:
    async with AsyncSessionLocal() as db:
        user = (await db.execute(select(User).where(User.email == email))).scalar_one()
        user.timezone = tz
        chat_id = 30_000_000 + user.id * 10 + chat_offset
        db.add(TelegramAccount(user_id=user.id, link_token=f"m-{user.id}", chat_id=chat_id))
        await db.commit()
        return user.id, chat_id


async def _create_course(client, headers, **extra) -> int:
    meds = (await client.get("/dict/medications")).json()
    r = await client.post(
        "/me/medications",
        headers=headers,
        json={"medication_code": meds[0]["code"], "dose_text": "1 таб.", **extra},
    )
    assert r.status_code == 200, r.text
    return r.json()["id"]


async def _create_reminder(user_id: int, **fields) -> int:
    async with AsyncSessionLocal() as db:
        reminder = Reminder(user_id=user_id, message=fields.pop("message", "m"), **fields)
        db.add(reminder)
        await db.commit()
        return reminder.id


async def _run(at_utc: datetime) -> AsyncMock:
    send = AsyncMock(return_value=True)
    with patch(SENDER_SEND, new=send):
        async with AsyncSessionLocal() as db:
            await send_due_reminders(db, now=at_utc)
    return send


async def _sent_ids(send: AsyncMock) -> list[int]:
    ids = []
    for call in send.await_args_list:
        markup = call.kwargs["reply_markup"] or {}
        for row in markup.get("inline_keyboard", []):
            for button in row:
                data = button.get("callback_data", "")
                if data.startswith("snooze:"):
                    ids.append(int(data.split(":")[1]))
    return ids


async def test_medication_reminder_api_validation(client, auth_headers, register_and_login, unique_email):
    course_id = await _create_course(client, auth_headers)
    base = {"type": "medication", "message": "Выпить таблетку", "scheduled_at": "2026-01-01T09:00:00"}

    r = await client.post("/me/reminders", headers=auth_headers, json=base)
    assert r.status_code == 400  # нет курса

    r = await client.post("/me/reminders", headers=auth_headers, json={**base, "patient_medication_id": course_id})
    assert r.status_code == 200, r.text
    assert r.json()["patient_medication_id"] == course_id

    other = await register_and_login("other-" + unique_email)
    r = await client.post("/me/reminders", headers=other, json={**base, "patient_medication_id": course_id})
    assert r.status_code == 400  # чужой курс

    # у других типов ссылка на курс не сохраняется
    r = await client.post(
        "/me/reminders",
        headers=auth_headers,
        json={**base, "type": "custom", "patient_medication_id": course_id},
    )
    assert r.json()["patient_medication_id"] is None


async def test_reminders_follow_user_timezone(client, auth_headers, unique_email):
    user_id, _ = await _setup_user(unique_email, tz="Asia/Almaty")  # UTC+5
    reminder_id = await _create_reminder(
        user_id, type="custom", repeat_type="daily", scheduled_at=datetime(2031, 3, 1, 9, 0)
    )

    # 03:30 UTC = 08:30 в Алматы — ещё рано
    assert reminder_id not in await _sent_ids(await _run(datetime(2031, 3, 1, 3, 30)))
    # 04:00 UTC = 09:00 в Алматы — пора
    assert reminder_id in await _sent_ids(await _run(datetime(2031, 3, 1, 4, 0)))

    async with AsyncSessionLocal() as db:
        reminder = await db.get(Reminder, reminder_id)
        assert reminder.scheduled_at == datetime(2031, 3, 2, 9, 0)
        assert reminder.sent_at == datetime(2031, 3, 1, 9, 0)


async def test_medication_reminder_message_and_buttons(client, auth_headers, unique_email):
    user_id, chat_id = await _setup_user(unique_email)
    course_id = await _create_course(client, auth_headers)
    reminder_id = await _create_reminder(
        user_id,
        type="medication",
        repeat_type="daily",
        patient_medication_id=course_id,
        scheduled_at=datetime(2031, 4, 1, 9, 0),
    )

    send = await _run(datetime(2031, 4, 1, 5, 0))
    call = next(c for c in send.await_args_list if c.kwargs["chat_id"] == chat_id)
    assert "💊" in call.kwargs["text"]
    assert "1 таб." in call.kwargs["text"]
    callbacks = [b.get("callback_data") for row in call.kwargs["reply_markup"]["inline_keyboard"] for b in row]
    assert f"med_taken:{reminder_id}" in callbacks
    assert f"snooze:{reminder_id}" in callbacks


async def test_inactive_course_skips_but_advances(client, auth_headers, unique_email):
    user_id, _ = await _setup_user(unique_email)
    course_id = await _create_course(client, auth_headers, ended_at="2031-01-31")
    reminder_id = await _create_reminder(
        user_id,
        type="medication",
        repeat_type="daily",
        patient_medication_id=course_id,
        scheduled_at=datetime(2031, 5, 1, 9, 0),
    )

    assert reminder_id not in await _sent_ids(await _run(datetime(2031, 5, 1, 5, 0)))
    async with AsyncSessionLocal() as db:
        assert (await db.get(Reminder, reminder_id)).scheduled_at == datetime(2031, 5, 2, 9, 0)


async def test_checkin_reminder_skipped_when_filled(client, auth_headers, unique_email):
    user_id, _ = await _setup_user(unique_email)
    reminder_id = await _create_reminder(
        user_id, type="daily_checkin", repeat_type="daily", scheduled_at=datetime(2031, 6, 1, 20, 0)
    )
    async with AsyncSessionLocal() as db:
        db.add(DailyCheckin(user_id=user_id, checkin_date=date(2031, 6, 1)))
        await db.commit()

    # 15:00 UTC = 20:00 в Алматы, дневник за 1 июня уже заполнен
    assert reminder_id not in await _sent_ids(await _run(datetime(2031, 6, 1, 15, 0)))
    async with AsyncSessionLocal() as db:
        assert (await db.get(Reminder, reminder_id)).scheduled_at == datetime(2031, 6, 2, 20, 0)

    # 2 июня дневник не заполнен — напоминание приходит
    assert reminder_id in await _sent_ids(await _run(datetime(2031, 6, 2, 15, 0)))


def _callback(action: str, reminder_id: int, chat_id: int) -> dict:
    return {
        "id": "cb-1",
        "data": f"{action}:{reminder_id}",
        "message": {"message_id": 42, "chat": {"id": chat_id}},
    }


async def test_medication_taken_button_logs_intake(client, auth_headers, unique_email):
    user_id, chat_id = await _setup_user(unique_email)
    course_id = await _create_course(client, auth_headers)
    reminder_id = await _create_reminder(
        user_id,
        type="medication",
        patient_medication_id=course_id,
        scheduled_at=datetime(2031, 7, 1, 9, 0),
    )

    answer = AsyncMock()
    edit = AsyncMock()
    with patch("app.services.reminder_actions.answer_callback_query", new=answer), \
            patch("app.services.reminder_actions.edit_message_reply_markup", new=edit):
        for _ in range(2):  # двойное нажатие
            async with AsyncSessionLocal() as db:
                await process_reminder_callback(db, _callback("med_taken", reminder_id, chat_id))

        # чужой чат не может отметить приём
        async with AsyncSessionLocal() as db:
            await process_reminder_callback(db, _callback("med_taken", reminder_id, chat_id + 1))

    texts = [c.kwargs["text"] for c in answer.await_args_list]
    assert texts == ["Приём записан ✅", "Приём уже отмечен ✅", "Напоминание не найдено"]
    assert edit.await_count == 2

    async with AsyncSessionLocal() as db:
        logs = (await db.execute(
            select(MedicationIntakeLog).where(MedicationIntakeLog.patient_medication_id == course_id)
        )).scalars().all()
    assert len(logs) == 1

    r = await client.get(f"/me/medications/{course_id}/logs", headers=auth_headers)
    assert len(r.json()) == 1


async def test_snooze_button_resends_later(client, auth_headers, unique_email):
    user_id, chat_id = await _setup_user(unique_email, tz="UTC")
    reminder_id = await _create_reminder(
        user_id, type="daily_checkin", repeat_type="daily", scheduled_at=datetime(2031, 8, 1, 9, 0)
    )

    assert reminder_id in await _sent_ids(await _run(datetime(2031, 8, 1, 9, 0)))

    snoozed_at = datetime(2031, 8, 1, 9, 5)
    with patch("app.services.reminder_actions.answer_callback_query", new=AsyncMock()), \
            patch("app.services.reminder_actions.edit_message_reply_markup", new=AsyncMock()), \
            patch("app.services.reminder_actions.local_now", return_value=snoozed_at):
        async with AsyncSessionLocal() as db:
            await process_reminder_callback(db, _callback("snooze", reminder_id, chat_id))

    async with AsyncSessionLocal() as db:
        reminder = await db.get(Reminder, reminder_id)
        assert reminder.snoozed_until == datetime(2031, 8, 1, 10, 5)
        assert reminder.scheduled_at == datetime(2031, 8, 2, 9, 0)  # расписание не сбито

    assert reminder_id not in await _sent_ids(await _run(datetime(2031, 8, 1, 10, 0)))
    assert reminder_id in await _sent_ids(await _run(datetime(2031, 8, 1, 10, 5)))

    async with AsyncSessionLocal() as db:
        reminder = await db.get(Reminder, reminder_id)
        assert reminder.snoozed_until is None
        assert reminder.scheduled_at == datetime(2031, 8, 2, 9, 0)
