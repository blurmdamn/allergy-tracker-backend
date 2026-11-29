from datetime import datetime, timezone
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.deps import get_current_user, get_db
from app.core.security import REMINDER_ACTION_TOKEN_TYPE, InvalidTokenError, decode_token
from app.models.push import PushSubscription
from app.models.users import User
from app.schemas.push import PushActionIn, PushActionOut, PushConfigOut, PushSubscriptionIn, PushUnsubscribeIn
from app.services.bot_texts import t
from app.services.push_service import is_push_configured, send_push_to_subscriptions
from app.services.reminder_actions import apply_reminder_action

router = APIRouter(tags=["Push"])


def _validate_endpoint(endpoint: str) -> None:
    # endpoint выдаёт push-сервис браузера; принимаем только https,
    # чтобы сервер не отправлял запросы на произвольные адреса
    parsed = urlparse(endpoint)
    if parsed.scheme != "https" or not parsed.hostname:
        raise HTTPException(status_code=400, detail="Invalid push endpoint")


@router.get("/push/config", response_model=PushConfigOut)
async def get_push_config():
    """Публичный VAPID-ключ для pushManager.subscribe()."""
    if not is_push_configured():
        return PushConfigOut(enabled=False)
    return PushConfigOut(enabled=True, public_key=settings.VAPID_PUBLIC_KEY)


@router.post("/me/push-subscriptions")
async def subscribe_push(
    payload: PushSubscriptionIn,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if not is_push_configured():
        raise HTTPException(status_code=400, detail="Push notifications are not configured on the server")

    _validate_endpoint(payload.endpoint)

    res = await db.execute(select(PushSubscription).where(PushSubscription.endpoint == payload.endpoint))
    subscription = res.scalar_one_or_none()

    if subscription is None:
        subscription = PushSubscription(endpoint=payload.endpoint)
        db.add(subscription)

    # устройство могло перейти к другому аккаунту (выход/вход)
    subscription.user_id = user.id
    subscription.p256dh = payload.keys.p256dh
    subscription.auth = payload.keys.auth
    subscription.user_agent = (request.headers.get("user-agent") or "")[:255] or None

    await db.commit()
    return {"message": "Subscribed"}


@router.post("/me/push-subscriptions/remove")
async def unsubscribe_push(
    payload: PushUnsubscribeIn,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await db.execute(
        delete(PushSubscription).where(
            PushSubscription.endpoint == payload.endpoint,
            PushSubscription.user_id == user.id,
        )
    )
    await db.commit()
    return {"message": "Unsubscribed"}


@router.post("/me/push-subscriptions/test")
async def send_test_push(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    res = await db.execute(select(PushSubscription).where(PushSubscription.user_id == user.id))
    subscriptions = list(res.scalars().all())
    if not subscriptions:
        raise HTTPException(status_code=400, detail="No push subscriptions")

    delivered = await send_push_to_subscriptions(
        db,
        subscriptions,
        {
            "title": "Allergy Tracker",
            "body": t(user.language, "push_test"),
            "url": "/",
            "tag": "test",
            "actions": [],
        },
    )
    await db.commit()

    if not delivered:
        raise HTTPException(status_code=502, detail="Push service did not accept the notification")
    return {"message": "Sent", "sent_at": datetime.now(timezone.utc)}


@router.post("/push/action", response_model=PushActionOut)
async def push_action(payload: PushActionIn, db: AsyncSession = Depends(get_db)):
    """
    Кнопка в push-уведомлении ("Принял(а)", "Через 1 час").
    Вызывается из service worker без входа: право на действие даёт
    подписанный токен из самого уведомления.
    """
    try:
        user_id, data = decode_token(payload.token, REMINDER_ACTION_TOKEN_TYPE)
        reminder_id = int(data["rid"])
    except (InvalidTokenError, KeyError, TypeError, ValueError):
        raise HTTPException(status_code=400, detail="Invalid or expired action token")

    message = await apply_reminder_action(db, user_id=user_id, reminder_id=reminder_id, action=payload.action)
    if message is None:
        raise HTTPException(status_code=404, detail="Reminder not found")

    return PushActionOut(message=message)
