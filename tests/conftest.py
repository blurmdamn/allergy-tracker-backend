"""
Интеграционные тесты работают с настоящей PostgreSQL-базой.

Запуск:
    export TEST_DATABASE_URL=postgresql+asyncpg://user:pass@localhost/allergy_test
    alembic upgrade head            # с DATABASE_URL=$TEST_DATABASE_URL
    python scripts/seed_dicts.py
    python scripts/seed_checkin_questions.py
    pytest

Без TEST_DATABASE_URL интеграционные тесты пропускаются,
unit-тесты (без БД) выполняются всегда.
"""
import os
import uuid

import pytest

TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL")

os.environ.setdefault("DATABASE_URL", TEST_DATABASE_URL or "postgresql+asyncpg://unused/unused")
os.environ.setdefault("SECRET_KEY", "test-secret-key-for-pytest-only-0123456789")
os.environ["TELEGRAM_ENABLED"] = "false"
os.environ["EMAIL_PROVIDER"] = "console"
# лимиты включаются точечно в тестах на них (фикстура rate_limits)
os.environ["RATE_LIMIT_ENABLED"] = "false"


@pytest.fixture(scope="session")
def requires_db():
    if not TEST_DATABASE_URL:
        pytest.skip("TEST_DATABASE_URL is not set")


@pytest.fixture(scope="session")
async def client(requires_db):
    import httpx

    from main import app

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test/api/v1") as c:
        yield c


async def _register_and_login(client, email: str, password: str = "password123") -> dict[str, str]:
    r = await client.post("/auth/register", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    r = await client.post("/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.fixture
def unique_email() -> str:
    return f"user-{uuid.uuid4().hex[:12]}@example.com"


@pytest.fixture
async def auth_headers(client, unique_email) -> dict[str, str]:
    return await _register_and_login(client, unique_email)


@pytest.fixture
def register_and_login(client):
    async def _inner(email: str, password: str = "password123"):
        return await _register_and_login(client, email, password)

    return _inner


@pytest.fixture
def rate_limits(monkeypatch):
    """Включает ограничение частоты запросов на время теста."""
    from app.core import rate_limit
    from app.core.config import settings

    rate_limit.reset_all()
    monkeypatch.setattr(settings, "RATE_LIMIT_ENABLED", True)
    yield rate_limit
    rate_limit.reset_all()
