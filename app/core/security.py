import hashlib
import hmac
from datetime import datetime, timedelta, timezone
from typing import Any

from jose import JWTError, jwt
from passlib.context import CryptContext

from app.core.config import settings

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

ACCESS_TOKEN_TYPE = "access"
REFRESH_TOKEN_TYPE = "refresh"
PASSWORD_RESET_TOKEN_TYPE = "password_reset"
REMINDER_ACTION_TOKEN_TYPE = "reminder_action"

# кнопки в push-уведомлении работают без входа в аккаунт, поэтому
# каждое уведомление несёт свой подписанный токен на действия с одним напоминанием
REMINDER_ACTION_TOKEN_EXPIRE_HOURS = 48

PASSWORD_RESET_TOKEN_EXPIRE_MINUTES = 30

# Хеш-заглушка для сравнения, когда пользователь не найден:
# время ответа /login не должно выдавать, существует ли email.
_DUMMY_PASSWORD_HASH = pwd_context.hash("dummy-password-for-timing")


class InvalidTokenError(Exception):
    pass


def hash_password(password: str) -> str:
    return pwd_context.hash(password)


def verify_password(password: str, password_hash: str | None) -> bool:
    # у аккаунтов, созданных через Telegram/Google, пароля может не быть
    if not password_hash:
        verify_password_dummy(password)
        return False
    return pwd_context.verify(password, password_hash)


MIN_SECRET_KEY_LENGTH = 32

# bcrypt учитывает только первые 72 байта пароля
MAX_PASSWORD_BYTES = 72


def validate_password_strength(password: str) -> str:
    if len(password.encode("utf-8")) > MAX_PASSWORD_BYTES:
        raise ValueError(f"Password must be at most {MAX_PASSWORD_BYTES} bytes")
    if password.strip() != password or not password.strip():
        raise ValueError("Password must not start or end with spaces")
    return password


def verify_password_dummy(password: str) -> None:
    pwd_context.verify(password, _DUMMY_PASSWORD_HASH)


def password_fingerprint(password_hash: str | None) -> str:
    """
    Короткий отпечаток текущего хеша пароля.
    Кладётся в reset-токен: после смены пароля отпечаток меняется,
    и ранее выданные ссылки сброса перестают работать (токен одноразовый).
    """
    return hmac.new(
        settings.SECRET_KEY.encode(),
        (password_hash or "").encode(),
        hashlib.sha256,
    ).hexdigest()[:16]


def _create_token(
    subject: str,
    token_type: str,
    expires_delta: timedelta,
    extra: dict[str, Any] | None = None,
) -> str:
    now = datetime.now(timezone.utc)
    payload: dict[str, Any] = {
        "sub": subject,
        "type": token_type,
        "iat": int(now.timestamp()),
        "exp": int((now + expires_delta).timestamp()),
    }
    if extra:
        payload.update(extra)

    return jwt.encode(payload, settings.SECRET_KEY, algorithm=settings.ALGORITHM)


def decode_token(token: str, expected_type: str) -> tuple[int, dict[str, Any]]:
    """
    Проверяет подпись, срок действия и тип токена.
    Возвращает (user_id, payload) или бросает InvalidTokenError.
    """
    try:
        payload = jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
    except JWTError as exc:
        raise InvalidTokenError from exc

    if payload.get("type") != expected_type:
        raise InvalidTokenError

    try:
        user_id = int(payload.get("sub"))
    except (TypeError, ValueError) as exc:
        raise InvalidTokenError from exc

    return user_id, payload


def create_access_token(user_id: int, role: str) -> str:
    return _create_token(
        subject=str(user_id),
        token_type=ACCESS_TOKEN_TYPE,
        expires_delta=timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES),
        extra={"role": role},
    )


def create_refresh_token(user_id: int, role: str, password_hash: str | None) -> str:
    # отпечаток пароля: после смены/сброса пароля старые refresh-токены
    # (другие устройства, украденные токены) перестают работать
    return _create_token(
        subject=str(user_id),
        token_type=REFRESH_TOKEN_TYPE,
        expires_delta=timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS),
        extra={"role": role, "pwd": password_fingerprint(password_hash)},
    )


def create_password_reset_token(user_id: int, password_hash: str | None) -> str:
    return _create_token(
        subject=str(user_id),
        token_type=PASSWORD_RESET_TOKEN_TYPE,
        expires_delta=timedelta(minutes=PASSWORD_RESET_TOKEN_EXPIRE_MINUTES),
        extra={"pwd": password_fingerprint(password_hash)},
    )


def create_reminder_action_token(user_id: int, reminder_id: int) -> str:
    return _create_token(
        subject=str(user_id),
        token_type=REMINDER_ACTION_TOKEN_TYPE,
        expires_delta=timedelta(hours=REMINDER_ACTION_TOKEN_EXPIRE_HOURS),
        extra={"rid": reminder_id},
    )
