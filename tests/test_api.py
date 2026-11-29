import uuid



async def test_health(client):
    r = await client.get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


async def test_auth_flow(client, unique_email):
    r = await client.post("/auth/register", json={"email": unique_email, "password": "password123"})
    assert r.status_code == 200
    assert r.json()["email"] == unique_email

    r = await client.post("/auth/register", json={"email": unique_email, "password": "password123"})
    assert r.status_code == 400

    r = await client.post("/auth/login", json={"email": unique_email, "password": "wrong-password"})
    assert r.status_code == 401

    r = await client.post("/auth/login", json={"email": unique_email, "password": "password123"})
    assert r.status_code == 200
    tokens = r.json()

    r = await client.get("/auth/me", headers={"Authorization": f"Bearer {tokens['access_token']}"})
    assert r.status_code == 200
    assert r.json()["email"] == unique_email

    # refresh-токен нельзя использовать как access
    r = await client.get("/auth/me", headers={"Authorization": f"Bearer {tokens['refresh_token']}"})
    assert r.status_code == 401

    r = await client.post("/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
    assert r.status_code == 200

    r = await client.post("/auth/refresh", json={"refresh_token": tokens["access_token"]})
    assert r.status_code == 401


async def test_register_rejects_non_patient_role(client, unique_email):
    r = await client.post(
        "/auth/register",
        json={"email": unique_email, "password": "password123", "role": "admin"},
    )
    assert r.status_code == 400


async def test_forgot_password_generic_response(client):
    r = await client.post("/auth/forgot-password", json={"email": "nobody-here@example.com"})
    assert r.status_code == 200


async def test_profile(client, auth_headers):
    r = await client.get("/me/profile", headers=auth_headers)
    assert r.status_code == 200
    assert r.json() == {"full_name": None, "birth_date": None, "sex": None, "timezone": "Asia/Almaty"}

    r = await client.put(
        "/me/profile",
        headers=auth_headers,
        json={"full_name": "Test", "birth_date": "1990-01-02", "sex": "female", "timezone": "Europe/Moscow"},
    )
    assert r.status_code == 200
    assert r.json() == {
        "full_name": "Test",
        "birth_date": "1990-01-02",
        "sex": "female",
        "timezone": "Europe/Moscow",
    }

    r = await client.put("/me/profile", headers=auth_headers, json={"timezone": "Mars/Base"})
    assert r.status_code == 422


async def test_allergy(client, auth_headers):
    allergens = (await client.get("/dict/allergens")).json()
    symptoms = (await client.get("/dict/symptoms")).json()
    assert allergens and symptoms

    r = await client.put(
        "/me/allergy",
        headers=auth_headers,
        json={
            "active_months": [5, 4, 4],
            "frequency": "daily",
            "allergen_codes": [allergens[0]["code"]],
            "symptom_codes": [symptoms[0]["code"]],
        },
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["active_months"] == [4, 5]
    assert body["allergen_codes"] == [allergens[0]["code"]]

    r = await client.put("/me/allergy", headers=auth_headers, json={"allergen_codes": ["nope"]})
    assert r.status_code == 400

    r = await client.put("/me/allergy", headers=auth_headers, json={"active_months": [13]})
    assert r.status_code in (400, 422)


async def _create_medication(client, headers) -> dict:
    meds = (await client.get("/dict/medications")).json()
    r = await client.post(
        "/me/medications",
        headers=headers,
        json={"medication_code": meds[0]["code"], "dose_text": "1 tab", "times_per_day": 1},
    )
    assert r.status_code == 200, r.text
    return r.json()


async def test_medications(client, auth_headers):
    med = await _create_medication(client, auth_headers)
    assert med["is_active"] is True

    r = await client.get("/me/medications", headers=auth_headers)
    assert [m["id"] for m in r.json()] == [med["id"]]
    assert r.json()[0]["medication_code"] == med["medication_code"]

    r = await client.patch(
        f"/me/medications/{med['id']}",
        headers=auth_headers,
        json={"treatment_effect": "partial", "is_active": False},
    )
    assert r.status_code == 200
    assert r.json()["treatment_effect"] == "partial"
    assert r.json()["is_active"] is False

    r = await client.post(
        f"/me/medications/{med['id']}/logs",
        headers=auth_headers,
        json={"dose_taken": 1, "effect": "good", "intake_date": "2026-01-01T10:00:00+05:00"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["logged_at"].startswith("2026-01-01T05:00:00")

    r = await client.get(f"/me/medications/{med['id']}/logs", headers=auth_headers)
    assert len(r.json()) == 1


async def test_medication_code_cannot_be_cleared(client, auth_headers):
    med = await _create_medication(client, auth_headers)
    r = await client.patch(
        f"/me/medications/{med['id']}", headers=auth_headers, json={"medication_code": None}
    )
    assert r.status_code in (400, 422)


async def test_medications_are_isolated_between_users(client, auth_headers, register_and_login):
    med = await _create_medication(client, auth_headers)
    other = await register_and_login(f"other-{uuid.uuid4().hex[:8]}@example.com")

    r = await client.get(f"/me/medications/{med['id']}", headers=other)
    assert r.status_code == 404
    r = await client.get(f"/me/medications/{med['id']}/logs", headers=other)
    assert r.status_code == 404


async def test_asit(client, auth_headers):
    allergens = (await client.get("/dict/allergens")).json()
    r = await client.post(
        "/me/asit/plans",
        headers=auth_headers,
        json={"regimen": "daily", "target_allergen_code": allergens[0]["code"], "interval_days": 1},
    )
    assert r.status_code == 200, r.text
    plan = r.json()
    assert plan["target_allergen_code"] == allergens[0]["code"]

    r = await client.get("/me/asit/plans", headers=auth_headers)
    assert r.json()[0]["target_allergen_code"] == allergens[0]["code"]

    r = await client.post("/me/asit/plans", headers=auth_headers, json={"regimen": "bad"})
    assert r.status_code in (400, 422)

    r = await client.post(
        f"/me/asit/plans/{plan['id']}/events",
        headers=auth_headers,
        json={"planned_date": "2099-01-01", "dose_value": "1"},
    )
    assert r.status_code == 200
    event = r.json()

    r = await client.patch(
        f"/me/asit/events/{event['id']}", headers=auth_headers, json={"status": "done"}
    )
    assert r.status_code == 200
    assert r.json()["status"] == "done"

    r = await client.patch(
        f"/me/asit/events/{event['id']}", headers=auth_headers, json={"status": "bad"}
    )
    assert r.status_code in (400, 422)


async def test_checkins(client, auth_headers):
    med = await _create_medication(client, auth_headers)
    questions = (await client.get("/me/checkins/questions")).json()
    codes = {q["code"]: q for q in questions}
    assert "runny_nose" in codes and "red_eyes" in codes

    payload = {
        "answers": [
            {"question_code": "runny_nose", "score_value": 3},
            {"question_code": "sneezing", "score_value": 2},
            {"question_code": "red_eyes", "score_value": 1},
        ],
        "medication_usage": [{"patient_medication_id": med["id"], "times_taken": 1, "effect": "good"}],
    }
    r = await client.put("/me/checkins/2026-05-10", headers=auth_headers, json=payload)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["nasal_score"] == 5
    assert body["ocular_score"] == 1
    assert body["symptom_total_score"] == 6
    assert body["medication_score"] == 1
    assert body["day_total_score"] == 7
    assert body["severity_level"] == "moderate"
    assert len(body["answers"]) == 3
    assert len(body["medication_usage"]) == 1

    r = await client.put("/me/checkins/2026-05-11", headers=auth_headers, json={"answers": []})
    assert r.status_code == 200

    r = await client.get("/me/checkins", headers=auth_headers)
    assert [c["checkin_date"] for c in r.json()] == ["2026-05-11", "2026-05-10"]
    assert len(r.json()[1]["answers"]) == 3

    r = await client.get("/me/checkins/calendar/month?year=2026&month=5", headers=auth_headers)
    assert len(r.json()["days"]) == 2

    r = await client.get("/me/checkins/2026-05-10", headers=auth_headers)
    assert r.status_code == 200

    r = await client.get("/me/checkins/2026-05-12", headers=auth_headers)
    assert r.status_code == 404

    dup = {"answers": [{"question_code": "runny_nose", "score_value": 1}] * 2}
    r = await client.put("/me/checkins/2026-05-12", headers=auth_headers, json=dup)
    assert r.status_code == 400

    r = await client.get("/me/report/summary?date_from=2026-05-01&date_to=2026-05-31", headers=auth_headers)
    assert r.status_code == 200, r.text
    stats = r.json()["stats"]
    assert stats["filled_checkins_count"] == 2
    assert stats["average_symptom_total_score"] == 3.0
    assert stats["max_day_total_score"] == 7

    r = await client.get("/me/dashboard", headers=auth_headers)
    assert r.status_code == 200
    assert r.json()["active_medications_count"] == 1


async def test_reminders(client, auth_headers):
    r = await client.post(
        "/me/reminders",
        headers=auth_headers,
        json={"type": "daily_checkin", "repeat_type": "daily", "message": "hi", "scheduled_at": "2026-01-01T09:00:00"},
    )
    assert r.status_code == 200, r.text
    reminder = r.json()

    r = await client.patch(
        f"/me/reminders/{reminder['id']}", headers=auth_headers, json={"active_months": None}
    )
    assert r.status_code == 200

    r = await client.post(
        "/me/reminders",
        headers=auth_headers,
        json={"type": "bad", "message": "hi", "scheduled_at": "2026-01-01T09:00:00"},
    )
    assert r.status_code in (400, 422)

    r = await client.delete(f"/me/reminders/{reminder['id']}", headers=auth_headers)
    assert r.status_code == 200
    r = await client.get(f"/me/reminders/{reminder['id']}", headers=auth_headers)
    assert r.status_code == 404


async def test_telegram_status(client, auth_headers):
    r = await client.get("/me/telegram/status", headers=auth_headers)
    assert r.status_code == 200
    assert r.json()["is_linked"] is False


async def test_dashboard_week_and_medications(client, auth_headers):
    from datetime import date, datetime, timedelta, timezone

    meds = (await client.get("/dict/medications")).json()
    r = await client.post(
        "/me/medications",
        headers=auth_headers,
        json={"medication_code": meds[0]["code"], "times_per_day": 2, "reminder_times": ["09:00", "21:00"]},
    )
    course_id = r.json()["id"]
    await client.post(
        f"/me/medications/{course_id}/logs",
        headers=auth_headers,
        json={"intake_date": datetime.now(timezone.utc).isoformat()},
    )
    # ended course is not shown
    await client.post(
        "/me/medications",
        headers=auth_headers,
        json={"medication_code": meds[1]["code"], "started_at": "2020-01-01", "ended_at": "2020-02-01"},
    )

    body = (await client.get("/me/dashboard", headers=auth_headers)).json()
    assert len(body["week"]) == 7
    assert date.fromisoformat(body["week"][0]["date"]) == date.fromisoformat(body["week"][-1]["date"]) - timedelta(days=6)

    assert len(body["medications_today"]) == 1
    med = body["medications_today"][0]
    assert med["patient_medication_id"] == course_id
    assert med["reminder_times"] == ["09:00", "21:00"]
    assert med["taken_today"] == 1
    assert med["last_taken_at"].endswith(("Z", "+00:00"))
