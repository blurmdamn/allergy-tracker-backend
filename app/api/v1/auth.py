import logging

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.deps import get_current_user, get_db
from app.core.emails import send_email
from app.core.timezones import DEFAULT_TIMEZONE
from app.core.security import (
    PASSWORD_RESET_TOKEN_TYPE,
    REFRESH_TOKEN_TYPE,
    InvalidTokenError,
    create_access_token,
    create_password_reset_token,
    create_refresh_token,
    decode_token,
    hash_password,
    password_fingerprint,
    verify_password,
    verify_password_dummy,
)
from app.models.users import User
from app.schemas.users import (
    ForgotPasswordRequest,
    RefreshRequest,
    ResetPasswordRequest,
    TokenPair,
    UserLogin,
    UserOut,
    UserRegister,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth", tags=["Auth"])


def _normalize_email(email: str) -> str:
    return email.strip().lower()


async def _get_user_by_email(db: AsyncSession, email: str) -> User | None:
    # Сравнение без учёта регистра: старые аккаунты могли быть
    # зарегистрированы с заглавными буквами в email.
    res = await db.execute(
        select(User).where(func.lower(User.email) == _normalize_email(email))
    )
    return res.scalars().first()


def _issue_tokens(user: User) -> TokenPair:
    return TokenPair(
        access_token=create_access_token(user_id=user.id, role=user.role),
        refresh_token=create_refresh_token(user_id=user.id, role=user.role),
    )


def _user_out(user: User) -> UserOut:
    return UserOut(id=user.id, email=user.email, role=user.role, timezone=user.timezone)


@router.post("/register", response_model=UserOut)
async def register(payload: UserRegister, db: AsyncSession = Depends(get_db)):
    if payload.role != "patient":
        raise HTTPException(status_code=400, detail="Only role 'patient' is allowed")

    if await _get_user_by_email(db, payload.email):
        raise HTTPException(status_code=400, detail="Email already registered")

    user = User(
        email=_normalize_email(payload.email),
        password_hash=hash_password(payload.password),
        role="patient",
        is_active=True,
        timezone=payload.timezone or DEFAULT_TIMEZONE,
    )
    db.add(user)

    try:
        await db.commit()
    except IntegrityError:
        # параллельная регистрация того же email
        await db.rollback()
        raise HTTPException(status_code=400, detail="Email already registered")

    await db.refresh(user)
    return _user_out(user)


@router.post("/login", response_model=TokenPair)
async def login(payload: UserLogin, db: AsyncSession = Depends(get_db)):
    user = await _get_user_by_email(db, payload.email)

    if not user:
        verify_password_dummy(payload.password)
        raise HTTPException(status_code=401, detail="Invalid credentials")

    if not verify_password(payload.password, user.password_hash) or not user.is_active:
        raise HTTPException(status_code=401, detail="Invalid credentials")

    return _issue_tokens(user)


@router.post("/refresh", response_model=TokenPair)
async def refresh(payload: RefreshRequest, db: AsyncSession = Depends(get_db)):
    invalid = HTTPException(status_code=401, detail="Invalid refresh token")

    try:
        user_id, _ = decode_token(payload.refresh_token, REFRESH_TOKEN_TYPE)
    except InvalidTokenError:
        raise invalid

    user = await db.get(User, user_id)
    if not user or not user.is_active:
        raise invalid

    return _issue_tokens(user)


@router.get("/me", response_model=UserOut)
async def me(user: User = Depends(get_current_user)):
    return _user_out(user)


@router.post("/forgot-password")
async def forgot_password(payload: ForgotPasswordRequest, db: AsyncSession = Depends(get_db)):
    generic_resp = {"message": "If the email exists, a reset link was sent"}

    user = await _get_user_by_email(db, payload.email)
    if not user or not user.is_active:
        return generic_resp

    token = create_password_reset_token(user.id, user.password_hash)
    reset_link = f"{settings.FRONTEND_BASE_URL.rstrip('/')}/reset-password?token={token}"

    try:
        await send_email(
            to_email=user.email,
            subject="Сброс пароля — Allergy Tracker",
            html=f"""
            <p>Вы запросили сброс пароля.</p>
            <p>Ссылка действительна ограниченное время.</p>
            <p><a href="{reset_link}">Сбросить пароль</a></p>
            <p>Если это были не вы — просто игнорируйте письмо.</p>
            """,
            text=f"Сброс пароля: {reset_link}",
        )
    except Exception:
        # Ответ не должен отличаться, иначе по ошибке можно понять, что email существует.
        logger.exception("Failed to send password reset email to user_id=%s", user.id)

    return generic_resp


@router.post("/reset-password")
async def reset_password(payload: ResetPasswordRequest, db: AsyncSession = Depends(get_db)):
    invalid = HTTPException(status_code=400, detail="Invalid or expired token")

    try:
        user_id, data = decode_token(payload.token, PASSWORD_RESET_TOKEN_TYPE)
    except InvalidTokenError:
        raise invalid

    user = await db.get(User, user_id)
    if not user or not user.is_active:
        raise invalid

    # токен одноразовый: после смены пароля отпечаток не совпадёт
    if data.get("pwd") != password_fingerprint(user.password_hash):
        raise invalid

    user.password_hash = hash_password(payload.new_password)
    await db.commit()

    return {"message": "Password successfully updated"}
