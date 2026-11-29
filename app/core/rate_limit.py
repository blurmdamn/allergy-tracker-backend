"""
Простое ограничение частоты запросов в памяти процесса.

Подходит для одного экземпляра приложения (как в docker-compose).
Если запускать несколько воркеров/серверов, счётчики у каждого свои —
тогда лимиты нужно переносить в Redis.
"""
from __future__ import annotations

import time
from collections import defaultdict, deque
from threading import Lock

from fastapi import HTTPException, Request

from app.core.config import settings


class RateLimiter:
    def __init__(self, name: str, limit: int, window_seconds: int) -> None:
        self.name = name
        self.limit = limit
        self.window_seconds = window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = Lock()

    def _prune(self, hits: deque[float], now: float) -> None:
        border = now - self.window_seconds
        while hits and hits[0] <= border:
            hits.popleft()

    def hit(self, key: str) -> None:
        """Засчитывает попытку; при превышении лимита — 429."""
        if not settings.RATE_LIMIT_ENABLED:
            return

        now = time.monotonic()
        with self._lock:
            hits = self._hits[key]
            self._prune(hits, now)

            if len(hits) >= self.limit:
                retry_after = int(hits[0] + self.window_seconds - now) + 1
                raise HTTPException(
                    status_code=429,
                    detail="Too many attempts, please try again later",
                    headers={"Retry-After": str(max(retry_after, 1))},
                )

            hits.append(now)

    def check(self, key: str) -> None:
        """Проверяет лимит, не засчитывая попытку (для счётчика неудачных входов)."""
        if not settings.RATE_LIMIT_ENABLED:
            return

        now = time.monotonic()
        with self._lock:
            hits = self._hits.get(key)
            if hits is None:
                return
            self._prune(hits, now)
            if len(hits) >= self.limit:
                retry_after = int(hits[0] + self.window_seconds - now) + 1
                raise HTTPException(
                    status_code=429,
                    detail="Too many failed attempts, please try again later",
                    headers={"Retry-After": str(max(retry_after, 1))},
                )

    def record(self, key: str) -> None:
        if not settings.RATE_LIMIT_ENABLED:
            return
        with self._lock:
            self._hits[key].append(time.monotonic())

    def reset(self, key: str | None = None) -> None:
        with self._lock:
            if key is None:
                self._hits.clear()
            else:
                self._hits.pop(key, None)


def client_ip(request: Request) -> str:
    # За reverse proxy запускайте uvicorn с --proxy-headers,
    # тогда request.client.host будет реальным адресом клиента.
    return request.client.host if request.client else "unknown"


# Лимиты на IP
login_by_ip = RateLimiter("login_ip", limit=20, window_seconds=60)
register_by_ip = RateLimiter("register_ip", limit=10, window_seconds=3600)
forgot_password_by_ip = RateLimiter("forgot_ip", limit=5, window_seconds=900)
reset_password_by_ip = RateLimiter("reset_ip", limit=10, window_seconds=900)
refresh_by_ip = RateLimiter("refresh_ip", limit=60, window_seconds=60)

# Лимиты на аккаунт: подбор пароля к конкретному email с разных IP
failed_login_by_email = RateLimiter("failed_login_email", limit=5, window_seconds=900)
forgot_password_by_email = RateLimiter("forgot_email", limit=3, window_seconds=3600)
password_check_by_user = RateLimiter("password_check_user", limit=5, window_seconds=900)

ALL_LIMITERS = (
    login_by_ip,
    register_by_ip,
    forgot_password_by_ip,
    reset_password_by_ip,
    refresh_by_ip,
    failed_login_by_email,
    forgot_password_by_email,
    password_check_by_user,
)


def reset_all() -> None:
    for limiter in ALL_LIMITERS:
        limiter.reset()
