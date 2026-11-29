"""
Web Push (уведомления браузера / установленного PWA).

Подписки, на которые push-сервис ответил 404/410 (пользователь отозвал
разрешение, удалил приложение), удаляются автоматически.
"""
from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timezone
from typing import Any

from pywebpush import WebPushException, webpush
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.push import PushSubscription

logger = logging.getLogger(__name__)

PUSH_TTL_SECONDS = 12 * 60 * 60
PUSH_TIMEOUT_SECONDS = 15

STATUS_OK = "ok"
STATUS_GONE = "gone"
STATUS_ERROR = "error"


def is_push_configured() -> bool:
    return bool(settings.VAPID_PUBLIC_KEY and settings.VAPID_PRIVATE_KEY)


def _send_sync(subscription: PushSubscription, payload: dict[str, Any]) -> str:
    try:
        webpush(
            subscription_info={
                "endpoint": subscription.endpoint,
                "keys": {"p256dh": subscription.p256dh, "auth": subscription.auth},
            },
            data=json.dumps(payload, ensure_ascii=False),
            vapid_private_key=settings.VAPID_PRIVATE_KEY,
            vapid_claims={"sub": settings.VAPID_SUBJECT},
            ttl=PUSH_TTL_SECONDS,
            timeout=PUSH_TIMEOUT_SECONDS,
        )
        return STATUS_OK
    except WebPushException as exc:
        status = getattr(exc.response, "status_code", None)
        if status in (404, 410):
            return STATUS_GONE
        logger.warning("Web push failed: %s", status or type(exc).__name__)
        return STATUS_ERROR
    except Exception as exc:  # сеть, неверный ключ подписки и т.п.
        logger.warning("Web push failed: %s", type(exc).__name__)
        return STATUS_ERROR


async def send_push(subscription: PushSubscription, payload: dict[str, Any]) -> str:
    if not is_push_configured():
        return STATUS_ERROR
    # pywebpush синхронный — не блокируем event loop
    return await asyncio.to_thread(_send_sync, subscription, payload)


async def send_push_to_subscriptions(
    db: AsyncSession,
    subscriptions: list[PushSubscription],
    payload: dict[str, Any],
) -> bool:
    """Отправляет на все устройства; True — если дошло хотя бы до одного. Без commit."""
    delivered = False
    gone_ids: list[int] = []

    for subscription in subscriptions:
        status = await send_push(subscription, payload)
        if status == STATUS_OK:
            delivered = True
            subscription.last_success_at = datetime.now(timezone.utc).replace(tzinfo=None)
        elif status == STATUS_GONE:
            gone_ids.append(subscription.id)

    if gone_ids:
        await db.execute(delete(PushSubscription).where(PushSubscription.id.in_(gone_ids)))

    return delivered


async def get_user_subscriptions(db: AsyncSession, user_ids: set[int]) -> dict[int, list[PushSubscription]]:
    if not user_ids or not is_push_configured():
        return {}

    res = await db.execute(select(PushSubscription).where(PushSubscription.user_id.in_(user_ids)))
    result: dict[int, list[PushSubscription]] = {}
    for subscription in res.scalars().all():
        result.setdefault(subscription.user_id, []).append(subscription)
    return result
