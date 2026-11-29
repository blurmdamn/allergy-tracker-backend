import pytest

from app.core.config import Settings


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("postgresql://u:p@host:5432/db", "postgresql+asyncpg://u:p@host:5432/db"),
        ("postgres://u:p@host/db", "postgresql+asyncpg://u:p@host/db"),
        ("postgresql+asyncpg://u:p@host/db", "postgresql+asyncpg://u:p@host/db"),
    ],
)
def test_database_url_driver(monkeypatch, raw, expected):
    monkeypatch.setenv("DATABASE_URL", raw)
    assert Settings(_env_file=None).DATABASE_URL == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("https://a.vercel.app, http://localhost:5173/", ["https://a.vercel.app", "http://localhost:5173"]),
        ('["https://a.vercel.app"]', ["https://a.vercel.app"]),
    ],
)
def test_cors_origins(monkeypatch, raw, expected):
    monkeypatch.setenv("BACKEND_CORS_ORIGINS", raw)
    assert Settings(_env_file=None).BACKEND_CORS_ORIGINS == expected
