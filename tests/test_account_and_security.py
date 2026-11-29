"""Смена пароля, лимиты, удаление данных, выгрузка и удаление аккаунта."""
import uuid
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func, select

from app.db.session import AsyncSessionLocal
from app.models.checkins import DailyCheckin
from app.models.meds import MedicationIntakeLog, PatientMedication
from app.models.reminders import Reminder
from app.models.users import User


async def _login(client, email, password="password123"):
    return await client.post("/auth/login", json={"email": email, "password": password})


async def test_password_rules(client, unique_email):
    r = await client.post("/auth/register", json={"email": unique_email, "password": "я" * 40})
    assert r.status_code == 422  # 80 байт > лимита bcrypt
    r = await client.post("/auth/register", json={"email": unique_email, "password": " password123"})
    assert r.status_code == 422


async def test_change_password_revokes_old_sessions(client, unique_email):
    await client.post("/auth/register", json={"email": unique_email, "password": "password123"})
    old = (await _login(client, unique_email)).json()
    headers = {"Authorization": f"Bearer {old['access_token']}"}

    r = await client.post(
        "/auth/change-password",
        headers=headers,
        json={"current_password": "wrong-password", "new_password": "newpassword1"},
    )
    assert r.status_code == 400

    r = await client.post(
        "/auth/change-password",
        headers=headers,
        json={"current_password": "password123", "new_password": "newpassword1"},
    )
    assert r.status_code == 200
    new = r.json()

    # старый refresh-токен (другое устройство) больше не работает, новый — работает
    assert (await client.post("/auth/refresh", json={"refresh_token": old["refresh_token"]})).status_code == 401
    assert (await client.post("/auth/refresh", json={"refresh_token": new["refresh_token"]})).status_code == 200

    assert (await _login(client, unique_email)).status_code == 401
    assert (await _login(client, unique_email, "newpassword1")).status_code == 200


async def test_login_rate_limit(client, unique_email, rate_limits):
    await client.post("/auth/register", json={"email": unique_email, "password": "password123"})

    for _ in range(5):
        assert (await _login(client, unique_email, "wrong-password")).status_code == 401

    # аккаунт заблокирован даже для правильного пароля
    r = await _login(client, unique_email)
    assert r.status_code == 429
    assert int(r.headers["Retry-After"]) > 0

    # другой аккаунт с того же IP не затронут
    other = "other-" + unique_email
    await client.post("/auth/register", json={"email": other, "password": "password123"})
    assert (await _login(client, other)).status_code == 200


async def test_successful_login_resets_failures(client, unique_email, rate_limits):
    await client.post("/auth/register", json={"email": unique_email, "password": "password123"})
    for _ in range(4):
        await _login(client, unique_email, "wrong-password")
    assert (await _login(client, unique_email)).status_code == 200
    for _ in range(4):
        assert (await _login(client, unique_email, "wrong-password")).status_code == 401


async def test_forgot_password_rate_limit(client, unique_email, rate_limits):
    for _ in range(3):
        assert (await client.post("/auth/forgot-password", json={"email": unique_email})).status_code == 200
    assert (await client.post("/auth/forgot-password", json={"email": unique_email})).status_code == 429


async def _course(client, headers, **extra) -> int:
    meds = (await client.get("/dict/medications")).json()
    r = await client.post("/me/medications", headers=headers, json={"medication_code": meds[0]["code"], **extra})
    assert r.status_code == 200, r.text
    return r.json()["id"]


async def test_delete_medication_course_with_history(client, auth_headers):
    course_id = await _course(client, auth_headers, times_per_day=1)
    await client.post(f"/me/medications/{course_id}/logs", headers=auth_headers, json={"dose_taken": 1})
    await client.post(f"/me/medications/{course_id}/reminders", headers=auth_headers, json={})
    r = await client.put(
        "/me/checkins/2026-02-01",
        headers=auth_headers,
        json={"medication_usage": [{"patient_medication_id": course_id, "times_taken": 1}]},
    )
    assert r.status_code == 200

    r = await client.delete(f"/me/medications/{course_id}", headers=auth_headers)
    assert r.status_code == 200
    assert (await client.get(f"/me/medications/{course_id}", headers=auth_headers)).status_code == 404

    # дневник остался, отметка о препарате удалена
    checkin = (await client.get("/me/checkins/2026-02-01", headers=auth_headers)).json()
    assert checkin["medication_usage"] == []

    async with AsyncSessionLocal() as db:
        logs = await db.scalar(select(func.count()).where(MedicationIntakeLog.patient_medication_id == course_id))
        reminders = await db.scalar(select(func.count()).where(Reminder.patient_medication_id == course_id))
    assert logs == 0 and reminders == 0


async def test_delete_asit_plan_event_and_checkin(client, auth_headers):
    plan = (await client.post("/me/asit/plans", headers=auth_headers, json={"regimen": "daily"})).json()
    events = []
    for day in ("2026-03-01", "2026-03-02"):
        r = await client.post(f"/me/asit/plans/{plan['id']}/events", headers=auth_headers, json={"planned_date": day})
        events.append(r.json())

    assert (await client.delete(f"/me/asit/events/{events[0]['id']}", headers=auth_headers)).status_code == 200
    remaining = (await client.get(f"/me/asit/plans/{plan['id']}/events", headers=auth_headers)).json()
    assert [e["id"] for e in remaining] == [events[1]["id"]]

    assert (await client.delete(f"/me/asit/plans/{plan['id']}", headers=auth_headers)).status_code == 200
    assert (await client.get(f"/me/asit/plans/{plan['id']}", headers=auth_headers)).status_code == 404

    await client.put("/me/checkins/2026-03-05", headers=auth_headers, json={"answers": []})
    assert (await client.delete("/me/checkins/2026-03-05", headers=auth_headers)).status_code == 200
    assert (await client.get("/me/checkins/2026-03-05", headers=auth_headers)).status_code == 404
    assert (await client.delete("/me/checkins/2026-03-05", headers=auth_headers)).status_code == 404


async def test_cannot_delete_other_users_data(client, auth_headers, register_and_login):
    course_id = await _course(client, auth_headers)
    plan = (await client.post("/me/asit/plans", headers=auth_headers, json={"regimen": "daily"})).json()
    other = await register_and_login(f"other-{uuid.uuid4().hex[:8]}@example.com")

    assert (await client.delete(f"/me/medications/{course_id}", headers=other)).status_code == 404
    assert (await client.delete(f"/me/asit/plans/{plan['id']}", headers=other)).status_code == 404
    assert (await client.get(f"/me/medications/{course_id}", headers=auth_headers)).status_code == 200


async def test_export_and_delete_account(client, unique_email):
    await client.post("/auth/register", json={"email": unique_email, "password": "password123"})
    headers = {"Authorization": f"Bearer {(await _login(client, unique_email)).json()['access_token']}"}

    await client.put("/me/profile", headers=headers, json={"full_name": "Export Me"})
    await client.put("/me/allergy", headers=headers, json={"active_months": [4, 5]})
    course_id = await _course(client, headers, reminder_times=["08:00"])
    await client.post(f"/me/medications/{course_id}/logs", headers=headers, json={"dose_taken": 1})
    plan = (await client.post("/me/asit/plans", headers=headers, json={"regimen": "daily"})).json()
    await client.post(f"/me/asit/plans/{plan['id']}/events", headers=headers, json={"planned_date": "2026-04-01"})
    await client.put(
        "/me/checkins/2026-04-01",
        headers=headers,
        json={"answers": [{"question_code": "runny_nose", "score_value": 2}]},
    )

    r = await client.get("/me/export", headers=headers)
    assert r.status_code == 200
    assert "attachment" in r.headers["content-disposition"]
    data = r.json()
    assert data["user"]["email"] == unique_email
    assert data["profile"]["full_name"] == "Export Me"
    assert data["allergy"]["active_months"] == [4, 5]
    assert len(data["medication_courses"][0]["intake_logs"]) == 1
    assert len(data["asit_plans"][0]["events"]) == 1
    assert data["checkins"][0]["answers"][0]["question_code"] == "runny_nose"
    assert len(data["reminders"]) == 1
    assert "password_hash" not in str(data)

    assert (await client.post("/me/delete", headers=headers, json={"password": "wrong"})).status_code == 400
    assert (await client.post("/me/delete", headers=headers, json={"password": "password123"})).status_code == 200

    assert (await _login(client, unique_email)).status_code == 401
    assert (await client.get("/auth/me", headers=headers)).status_code == 401
    async with AsyncSessionLocal() as db:
        assert await db.scalar(select(func.count()).where(func.lower(User.email) == unique_email)) == 0
        assert await db.scalar(select(func.count()).where(PatientMedication.id == course_id)) == 0

    # email снова свободен
    r = await client.post("/auth/register", json={"email": unique_email, "password": "password123"})
    assert r.status_code == 200


async def test_report_adherence(client, auth_headers):
    today = date.today()
    start = today - timedelta(days=9)
    course_id = await _course(client, auth_headers, times_per_day=2, started_at=str(start))
    for _ in range(5):
        r = await client.post(
            f"/me/medications/{course_id}/logs",
            headers=auth_headers,
            json={"intake_date": datetime.now(timezone.utc).isoformat()},
        )
        assert r.status_code == 200
    await client.put(f"/me/checkins/{today}", headers=auth_headers, json={"answers": []})

    r = await client.get(
        f"/me/report/summary?date_from={start}&date_to={today + timedelta(days=20)}",
        headers=auth_headers,
    )
    assert r.status_code == 200, r.text
    body = r.json()
    adherence = next(a for a in body["medication_adherence"] if a["patient_medication_id"] == course_id)
    # будущие дни не считаются; граница "сегодня" — по зоне пользователя, допускаем ±1 день
    assert adherence["days_on_course"] in (9, 10, 11)
    assert adherence["expected_intakes"] == adherence["days_on_course"] * 2
    assert adherence["logged_intakes"] == 5
    assert 0 < adherence["adherence_percent"] <= 100
    assert 0 < body["stats"]["checkin_fill_percent"] <= 100
