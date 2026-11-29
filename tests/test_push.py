"""Push-уведомления: подписки, отправка напоминаний, кнопки из уведомления."""
from datetime import datetime
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import func, select

from app.core.config import settings
from app.core.security import create_reminder_action_token
from app.db.session import AsyncSessionLocal
from app.models.meds import MedicationIntakeLog
from app.models.push import PushSubscription
from app.models.reminders import Reminder
from app.models.users import User
from app.services.reminder_sender import send_due_reminders

# сгенерировано scripts/generate_vapid_keys.py только для тестов
TEST_PUBLIC_KEY = "BCXbJYQ8yeWh3bTk3aXrjS1V3y4Pf2PoU1L0E6S-c9i5Jx8-5pTQd3dE3Lr6S3t9cMIhuGmCgR2Uq4Y0aLrDq2A"
TEST_PRIVATE_KEY = "z4c1oWBa0c0m3xPgk3tQf1oP3kUoQvJm2rX4u0e2b9Q"


@pytest.fixture
def push_enabled(monkeypatch):
    monkeypatch.setattr(settings, "VAPID_PUBLIC_KEY", TEST_PUBLIC_KEY)
    monkeypatch.setattr(settings, "VAPID_PRIVATE_KEY", TEST_PRIVATE_KEY)


def _subscription(n: int) -> dict:
    return {
        "endpoint": f"https://fcm.googleapis.com/fcm/send/test-{n}",
        "keys": {"p256dh": "BPublicKeyFromBrowser", "auth": "authsecret"},
    }


async def _user(email: str) -> User:
    async with AsyncSessionLocal() as db:
        return (await db.execute(select(User).where(User.email == email))).scalar_one()


async def test_push_config(client, push_enabled):
    r = await client.get("/push/config")
    assert r.json() == {"enabled": True, "public_key": TEST_PUBLIC_KEY}


async def test_push_config_disabled(client):
    assert (await client.get("/push/config")).json() == {"enabled": False, "public_key": None}


async def test_subscribe_validation_and_reassign(client, auth_headers, register_and_login, unique_email, push_enabled):
    r = await client.post(
        "/me/push-subscriptions",
        headers=auth_headers,
        json={"endpoint": "http://internal.local/x", "keys": {"p256dh": "a", "auth": "b"}},
    )
    assert r.status_code == 400

    sub = _subscription(abs(hash(unique_email)))
    assert (await client.post("/me/push-subscriptions", headers=auth_headers, json=sub)).status_code == 200
    # повторная подписка того же устройства не создаёт дубль
    assert (await client.post("/me/push-subscriptions", headers=auth_headers, json=sub)).status_code == 200
    settings_ = (await client.get("/me/notification-settings", headers=auth_headers)).json()
    assert settings_["push_devices"] == 1

    # на этом устройстве вошёл другой пользователь — подписка переходит к нему
    other = await register_and_login("other-" + unique_email)
    await client.post("/me/push-subscriptions", headers=other, json=sub)
    assert (await client.get("/me/notification-settings", headers=auth_headers)).json()["push_devices"] == 0
    assert (await client.get("/me/notification-settings", headers=other)).json()["push_devices"] == 1

    await client.post("/me/push-subscriptions/remove", headers=other, json={"endpoint": sub["endpoint"]})
    assert (await client.get("/me/notification-settings", headers=other)).json()["push_devices"] == 0


async def test_reminder_sent_via_push_without_telegram(client, auth_headers, unique_email, push_enabled):
    user = await _user(unique_email)
    sub = _subscription(user.id * 1000 + 1)
    gone = _subscription(user.id * 1000 + 2)
    await client.post("/me/push-subscriptions", headers=auth_headers, json=sub)
    await client.post("/me/push-subscriptions", headers=auth_headers, json=gone)

    meds = (await client.get("/dict/medications")).json()
    course = (await client.post(
        "/me/medications", headers=auth_headers, json={"medication_code": meds[0]["code"], "dose_text": "10 мг"}
    )).json()
    async with AsyncSessionLocal() as db:
        reminder = Reminder(
            user_id=user.id, type="medication", repeat_type="daily", message="Пора",
            patient_medication_id=course["id"], scheduled_at=datetime(2033, 1, 1, 9, 0),
        )
        db.add(reminder)
        await db.commit()
        reminder_id = reminder.id

    sent = []

    def fake_send(subscription, payload):
        sent.append((subscription.endpoint, payload))
        return "gone" if subscription.endpoint == gone["endpoint"] else "ok"

    with patch("app.services.push_service._send_sync", side_effect=fake_send), \
            patch("app.services.reminder_sender.send_telegram_message", new=AsyncMock(return_value=False)):
        async with AsyncSessionLocal() as db:
            await send_due_reminders(db, now=datetime(2033, 1, 1, 4, 0))  # 09:00 Алматы

    mine = [payload for endpoint, payload in sent if endpoint in (sub["endpoint"], gone["endpoint"])]
    assert len(mine) == 2
    payload = mine[0]
    assert payload["reminder_id"] == reminder_id
    assert "10 мг" in payload["body"]
    assert [a["action"] for a in payload["actions"]] == ["med_taken", "snooze"]
    assert payload["url"] == "/medications"

    async with AsyncSessionLocal() as db:
        assert (await db.get(Reminder, reminder_id)).scheduled_at == datetime(2033, 1, 2, 9, 0)
        endpoints = (await db.execute(
            select(PushSubscription.endpoint).where(PushSubscription.user_id == user.id)
        )).scalars().all()
    # отозванная подписка удалена
    assert endpoints == [sub["endpoint"]]

    # кнопка "Принял(а)" прямо из уведомления, без входа
    token = payload["action_token"]
    r = await client.post("/push/action", json={"token": token, "action": "med_taken"})
    assert r.status_code == 200
    assert r.json()["message"] == "Приём записан ✅"
    async with AsyncSessionLocal() as db:
        count = await db.scalar(
            select(func.count()).where(MedicationIntakeLog.patient_medication_id == course["id"])
        )
    assert count == 1
    logs = (await client.get(f"/me/medications/{course['id']}/logs", headers=auth_headers)).json()
    assert logs[0]["note"] == "Отмечено из уведомления"

    r = await client.post("/push/action", json={"token": token, "action": "snooze"})
    assert r.status_code == 200
    async with AsyncSessionLocal() as db:
        assert (await db.get(Reminder, reminder_id)).snoozed_until is not None


async def test_push_action_token_checks(client, auth_headers, unique_email, register_and_login):
    user = await _user(unique_email)
    async with AsyncSessionLocal() as db:
        reminder = Reminder(user_id=user.id, type="custom", message="m", scheduled_at=datetime(2033, 2, 1, 9, 0))
        db.add(reminder)
        await db.commit()
        reminder_id = reminder.id

    r = await client.post("/push/action", json={"token": "garbage", "action": "snooze"})
    assert r.status_code == 400

    # токен другого пользователя не даёт доступа к чужому напоминанию
    other = await _user((await register_and_login("other-" + unique_email)) and "other-" + unique_email)
    forged = create_reminder_action_token(other.id, reminder_id)
    r = await client.post("/push/action", json={"token": forged, "action": "snooze"})
    assert r.status_code == 404

    # обычный access-токен не подходит как токен действия
    r = await client.post(
        "/push/action",
        json={"token": auth_headers["Authorization"].split()[1], "action": "snooze"},
    )
    assert r.status_code == 400


async def test_test_push_endpoint(client, auth_headers, unique_email, push_enabled):
    assert (await client.post("/me/push-subscriptions/test", headers=auth_headers)).status_code == 400
    user = await _user(unique_email)
    await client.post("/me/push-subscriptions", headers=auth_headers, json=_subscription(user.id * 1000 + 5))
    with patch("app.services.push_service._send_sync", return_value="ok"):
        r = await client.post("/me/push-subscriptions/test", headers=auth_headers)
    assert r.status_code == 200
