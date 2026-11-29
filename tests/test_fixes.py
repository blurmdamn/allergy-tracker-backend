from datetime import datetime, timedelta
from unittest.mock import AsyncMock, patch

from sqlalchemy import select

from app.db.session import AsyncSessionLocal
from app.models.reminders import Reminder
from app.models.telegram import TelegramAccount
from app.models.users import User


async def _user_id(email: str) -> int:
    async with AsyncSessionLocal() as db:
        res = await db.execute(select(User.id).where(User.email == email))
        return res.scalar_one()


async def test_email_is_case_insensitive(client, unique_email):
    r = await client.post("/auth/register", json={"email": unique_email.upper(), "password": "password123"})
    assert r.status_code == 200
    assert r.json()["email"] == unique_email

    r = await client.post("/auth/register", json={"email": unique_email, "password": "password123"})
    assert r.status_code == 400

    r = await client.post("/auth/login", json={"email": unique_email.upper(), "password": "password123"})
    assert r.status_code == 200


async def test_password_reset_token_is_single_use(client, unique_email):
    await client.post("/auth/register", json={"email": unique_email, "password": "password123"})

    with patch("app.api.v1.auth.send_email", new=AsyncMock()) as send:
        r = await client.post("/auth/forgot-password", json={"email": unique_email})
    assert r.status_code == 200
    token = send.await_args.kwargs["text"].split("token=")[1]

    r = await client.post("/auth/reset-password", json={"token": token, "new_password": "newpassword1"})
    assert r.status_code == 200

    r = await client.post("/auth/login", json={"email": unique_email, "password": "newpassword1"})
    assert r.status_code == 200

    # повторное использование той же ссылки запрещено
    r = await client.post("/auth/reset-password", json={"token": token, "new_password": "hacked-pass"})
    assert r.status_code == 400

    r = await client.post("/auth/reset-password", json={"token": "garbage", "new_password": "hacked-pass"})
    assert r.status_code == 400


async def test_forgot_password_hides_email_errors(client, unique_email):
    await client.post("/auth/register", json={"email": unique_email, "password": "password123"})
    with patch("app.api.v1.auth.send_email", new=AsyncMock(side_effect=RuntimeError("smtp down"))):
        r = await client.post("/auth/forgot-password", json={"email": unique_email})
    assert r.status_code == 200


async def test_input_validation_returns_422_instead_of_500(client, auth_headers):
    r = await client.put("/me/profile", headers=auth_headers, json={"sex": "unknown"})
    assert r.status_code == 422

    meds = (await client.get("/dict/medications")).json()
    r = await client.post(
        "/me/medications",
        headers=auth_headers,
        json={"medication_code": meds[0]["code"], "dose_text": "x" * 65},
    )
    assert r.status_code == 422

    r = await client.post(
        "/me/reminders",
        headers=auth_headers,
        json={"type": "custom", "message": "m", "scheduled_at": "2026-01-01T09:00:00", "active_months": [0]},
    )
    assert r.status_code == 422


async def test_reminder_with_timezone_is_converted_to_user_zone(client, auth_headers):
    r = await client.post(
        "/me/reminders",
        headers=auth_headers,
        json={"type": "custom", "message": "m", "scheduled_at": "2026-01-01T09:00:00+03:00"},
    )
    assert r.status_code == 200, r.text
    # 09:00 МСК = 11:00 в Алматы (UTC+5)
    assert r.json()["scheduled_at"] == "2026-01-01T11:00:00"


async def test_telegram_link_token_is_single_use(client, auth_headers, unique_email):
    from app.services.telegram_service import process_telegram_start_message

    link = (await client.get("/me/telegram/link", headers=auth_headers)).json()
    token = link["link_token"]
    chat_id = int(datetime.now().timestamp() * 1000)

    with patch("app.services.telegram_service.send_telegram_message", new=AsyncMock(return_value=True)):
        async with AsyncSessionLocal() as db:
            assert await process_telegram_start_message(
                db, chat_id=chat_id, token=token, username="u", first_name="f"
            )

        status = (await client.get("/me/telegram/status", headers=auth_headers)).json()
        assert status["is_linked"] is True
        assert status["chat_id"] == chat_id

        # та же ссылка больше не работает (нельзя перехватить напоминания)
        async with AsyncSessionLocal() as db:
            assert not await process_telegram_start_message(
                db, chat_id=chat_id + 1, token=token, username="x", first_name="x"
            )

    status = (await client.get("/me/telegram/status", headers=auth_headers)).json()
    assert status["chat_id"] == chat_id


async def test_same_chat_can_move_to_another_account(client, register_and_login, unique_email):
    from app.services.telegram_service import process_telegram_start_message

    first = await register_and_login(unique_email)
    second = await register_and_login("second-" + unique_email)
    chat_id = int(datetime.now().timestamp() * 1000) + 7

    with patch("app.services.telegram_service.send_telegram_message", new=AsyncMock(return_value=True)):
        for headers in (first, second):
            token = (await client.get("/me/telegram/link", headers=headers)).json()["link_token"]
            async with AsyncSessionLocal() as db:
                assert await process_telegram_start_message(
                    db, chat_id=chat_id, token=token, username=None, first_name=None
                )

    assert (await client.get("/me/telegram/status", headers=first)).json()["is_linked"] is False
    assert (await client.get("/me/telegram/status", headers=second)).json()["chat_id"] == chat_id


async def test_repeating_reminders_are_sent_again(client, auth_headers, unique_email):
    from app.services.reminder_sender import send_due_reminders

    user_id = await _user_id(unique_email)
    now = datetime(2030, 6, 10, 12, 0)  # UTC; у пользователя Asia/Almaty -> 17:00

    async with AsyncSessionLocal() as db:
        own_chat_id = 10_000_000 + user_id
        db.add(TelegramAccount(user_id=user_id, link_token=f"t-{user_id}", chat_id=own_chat_id))
        daily = Reminder(user_id=user_id, type="daily_checkin", repeat_type="daily",
                         message="daily", scheduled_at=datetime(2030, 6, 10, 9, 0))
        once = Reminder(user_id=user_id, type="custom", repeat_type="none",
                        message="once", scheduled_at=datetime(2030, 6, 10, 9, 0))
        off_season = Reminder(user_id=user_id, type="custom", repeat_type="weekly",
                              message="winter", scheduled_at=datetime(2030, 6, 1, 9, 0), active_months=[1])
        db.add_all([daily, once, off_season])
        await db.commit()
        ids = (daily.id, once.id, off_season.id)

    send = AsyncMock(return_value=True)

    async def run(at: datetime) -> list[int]:
        send.reset_mock()
        async with AsyncSessionLocal() as db:
            await send_due_reminders(db, now=at)
        # только отправки этому пользователю: в общей тестовой БД есть и чужие напоминания
        return [c.kwargs["chat_id"] for c in send.await_args_list if c.kwargs["chat_id"] == own_chat_id]

    async def load(reminder_id: int) -> Reminder:
        async with AsyncSessionLocal() as db:
            return await db.get(Reminder, reminder_id)

    with patch("app.services.reminder_sender.send_telegram_message", new=send):
        assert len(await run(now)) == 2  # daily + once
        assert (await load(ids[0])).scheduled_at == datetime(2030, 6, 11, 9, 0)
        assert (await load(ids[1])).sent_at == datetime(2030, 6, 10, 17, 0)
        # не в сезон: не отправлено, но расписание сдвинуто
        assert (await load(ids[2])).scheduled_at == datetime(2030, 6, 15, 9, 0)

        # в ту же минуту повторно ничего не уходит
        assert await run(now + timedelta(minutes=1)) == []

        # на следующий день повторяющееся уходит снова, одноразовое — нет
        assert len(await run(datetime(2030, 6, 11, 9, 0))) == 1
        assert (await load(ids[0])).scheduled_at == datetime(2030, 6, 12, 9, 0)


async def test_failed_send_is_retried(client, auth_headers, unique_email):
    from app.services.reminder_sender import send_due_reminders

    user_id = await _user_id(unique_email)
    async with AsyncSessionLocal() as db:
        db.add(TelegramAccount(user_id=user_id, link_token=f"t-{user_id}", chat_id=20_000_000 + user_id))
        reminder = Reminder(user_id=user_id, type="custom", repeat_type="none",
                            message="m", scheduled_at=datetime(2030, 7, 1, 9, 0))
        db.add(reminder)
        await db.commit()

    now = datetime(2030, 7, 1, 9, 30)
    with patch("app.services.reminder_sender.send_telegram_message", new=AsyncMock(side_effect=RuntimeError)):
        async with AsyncSessionLocal() as db:
            assert await send_due_reminders(db, now=now) == 0

    with patch("app.services.reminder_sender.send_telegram_message", new=AsyncMock(return_value=True)):
        async with AsyncSessionLocal() as db:
            assert await send_due_reminders(db, now=now) >= 1
