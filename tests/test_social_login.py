"""Вход через Telegram и Google, регистрация с токенами, онбординг."""
import hashlib
import hmac
import time
import uuid
from unittest.mock import AsyncMock, patch

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from jose import jwk, jwt
from sqlalchemy import select

from app.core.config import settings
from app.db.session import AsyncSessionLocal
from app.models.telegram import TelegramAccount

BOT_TOKEN = "123456:TEST-bot-token"
GOOGLE_CLIENT_ID = "test-client.apps.googleusercontent.com"


@pytest.fixture
def telegram_login(monkeypatch):
    monkeypatch.setattr(settings, "TELEGRAM_BOT_TOKEN", BOT_TOKEN)
    monkeypatch.setattr(settings, "TELEGRAM_BOT_USERNAME", "@allergy_test_bot")


def _telegram_payload(telegram_id: int, auth_date: int | None = None, **extra) -> dict:
    data = {"id": telegram_id, "first_name": "Ann", "username": "ann", "auth_date": auth_date or int(time.time())}
    check = "\n".join(f"{k}={data[k]}" for k in sorted(data))
    secret = hashlib.sha256(BOT_TOKEN.encode()).digest()
    data["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return {**data, **extra}


async def test_register_returns_tokens_and_flags(client, unique_email):
    r = await client.post("/auth/register", json={"email": unique_email, "password": "password123", "timezone": "Europe/Moscow"})
    assert r.status_code == 200
    body = r.json()
    assert body["access_token"] and body["refresh_token"]
    assert body["has_password"] is True
    assert body["onboarding_completed"] is False

    headers = {"Authorization": f"Bearer {body['access_token']}"}
    assert (await client.post("/me/onboarding/complete", headers=headers)).status_code == 200
    assert (await client.get("/auth/me", headers=headers)).json()["onboarding_completed"] is True


async def test_providers(client, telegram_login, monkeypatch):
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_ID", GOOGLE_CLIENT_ID)
    assert (await client.get("/auth/providers")).json() == {
        "google_client_id": GOOGLE_CLIENT_ID,
        "telegram_bot_username": "allergy_test_bot",
        "telegram_bot_id": 123456,
    }


async def test_telegram_login_creates_account_with_linked_bot(client, telegram_login):
    telegram_id = 900_000_000 + uuid.uuid4().int % 1_000_000
    send = AsyncMock(return_value=True)
    with patch("app.services.telegram_service.send_telegram_message", new=send):
        r = await client.post("/auth/telegram", json=_telegram_payload(telegram_id, language="kk", timezone="Asia/Almaty"))
    assert r.status_code == 200, r.text
    assert r.json()["is_new_user"] is True
    headers = {"Authorization": f"Bearer {r.json()['access_token']}"}

    me = (await client.get("/auth/me", headers=headers)).json()
    assert me["email"] is None
    assert me["has_password"] is False
    assert me["language"] == "kk"
    assert send.await_args.kwargs["chat_id"] == telegram_id  # приветствие от бота

    settings_ = (await client.get("/me/notification-settings", headers=headers)).json()
    assert settings_["telegram_linked"] is True
    assert settings_["checkin_reminder_time"] == "21:00:00"

    # повторный вход — тот же аккаунт
    r = await client.post("/auth/telegram", json=_telegram_payload(telegram_id))
    assert r.json()["is_new_user"] is False
    me2 = (await client.get("/auth/me", headers={"Authorization": f"Bearer {r.json()['access_token']}"})).json()
    assert me2["id"] == me["id"]

    # единственный способ входа нельзя отвязать
    assert (await client.delete("/me/telegram/unlink", headers=headers)).status_code == 400

    # удаление аккаунта без пароля — только с явным подтверждением
    assert (await client.post("/me/delete", headers=headers, json={})).status_code == 400
    assert (await client.post("/me/delete", headers=headers, json={"confirm": True})).status_code == 200


async def test_telegram_login_finds_account_linked_by_qr(client, auth_headers, unique_email, telegram_login):
    telegram_id = 910_000_000 + uuid.uuid4().int % 1_000_000
    async with AsyncSessionLocal() as db:
        from app.models.users import User
        user = (await db.execute(select(User).where(User.email == unique_email))).scalar_one()
        db.add(TelegramAccount(user_id=user.id, link_token=f"q-{user.id}", chat_id=telegram_id))
        await db.commit()
        user_id = user.id

    r = await client.post("/auth/telegram", json=_telegram_payload(telegram_id))
    assert r.json()["is_new_user"] is False
    me = (await client.get("/auth/me", headers={"Authorization": f"Bearer {r.json()['access_token']}"})).json()
    assert me["id"] == user_id


async def test_telegram_login_rejects_bad_data(client, telegram_login):
    payload = _telegram_payload(123)
    assert (await client.post("/auth/telegram", json={**payload, "first_name": "Mallory"})).status_code == 401
    assert (await client.post("/auth/telegram", json={**payload, "hash": "0" * 64})).status_code == 401
    old = _telegram_payload(123, auth_date=int(time.time()) - 2 * 24 * 3600)
    assert (await client.post("/auth/telegram", json=old)).status_code == 401


async def test_telegram_login_not_configured(client):
    assert (await client.post("/auth/telegram", json=_telegram_payload(1))).status_code == 401


# ---------- Google ----------

_rsa_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_PRIVATE_PEM = _rsa_key.private_bytes(
    serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
).decode()
_PUBLIC_JWK = {
    **jwk.construct(
        _rsa_key.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
        ).decode(),
        "RS256",
    ).to_dict(),
    "kid": "test-key",
    "use": "sig",
}


def _google_token(sub: str, email: str, *, verified=True, aud=GOOGLE_CLIENT_ID, iss="https://accounts.google.com") -> str:
    now = int(time.time())
    claims = {"sub": sub, "email": email, "email_verified": verified, "aud": aud, "iss": iss,
              "iat": now, "exp": now + 3600, "name": "Ann"}
    return jwt.encode(claims, _PRIVATE_PEM, algorithm="RS256", headers={"kid": "test-key"})


@pytest.fixture
def google_login(monkeypatch):
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_ID", GOOGLE_CLIENT_ID)
    with patch("app.services.social_auth._get_google_jwks", new=AsyncMock(return_value={"keys": [_PUBLIC_JWK]})):
        yield


async def test_google_login_new_and_existing(client, google_login):
    sub = uuid.uuid4().hex
    email = f"g-{sub[:10]}@gmail.com"
    r = await client.post("/auth/google", json={"credential": _google_token(sub, email.upper()), "language": "en"})
    assert r.status_code == 200, r.text
    assert r.json()["is_new_user"] is True
    me = (await client.get("/auth/me", headers={"Authorization": f"Bearer {r.json()['access_token']}"})).json()
    assert me["email"] == email
    assert me["has_password"] is False
    assert me["language"] == "en"

    r = await client.post("/auth/google", json={"credential": _google_token(sub, email)})
    assert r.json()["is_new_user"] is False

    # пароль можно задать без текущего
    headers = {"Authorization": f"Bearer {r.json()['access_token']}"}
    r = await client.post("/auth/change-password", headers=headers, json={"new_password": "newpassword1"})
    assert r.status_code == 200
    assert (await client.post("/auth/login", json={"email": email, "password": "newpassword1"})).status_code == 200


async def test_google_links_existing_password_account(client, unique_email, google_login):
    await client.post("/auth/register", json={"email": unique_email, "password": "password123"})
    r = await client.post("/auth/google", json={"credential": _google_token(uuid.uuid4().hex, unique_email)})
    assert r.json()["is_new_user"] is False
    me = (await client.get("/auth/me", headers={"Authorization": f"Bearer {r.json()['access_token']}"})).json()
    assert me["email"] == unique_email and me["has_password"] is True


async def test_google_rejects_bad_tokens(client, google_login):
    sub = uuid.uuid4().hex
    for token in (
        _google_token(sub, "x@gmail.com", verified=False),
        _google_token(sub, "x@gmail.com", aud="someone-else"),
        _google_token(sub, "x@gmail.com", iss="https://evil.example.com"),
        "not-a-jwt",
    ):
        assert (await client.post("/auth/google", json={"credential": token})).status_code == 401

    other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    forged = jwt.encode(
        {"sub": sub, "email": "x@gmail.com", "email_verified": True, "aud": GOOGLE_CLIENT_ID,
         "iss": "accounts.google.com", "exp": int(time.time()) + 60},
        other_key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                serialization.NoEncryption()).decode(),
        algorithm="RS256", headers={"kid": "test-key"},
    )
    assert (await client.post("/auth/google", json={"credential": forged})).status_code == 401


